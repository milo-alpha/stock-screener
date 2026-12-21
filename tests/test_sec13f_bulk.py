"""SEC 13F bulk ingest: synthetic ZIPs, amendment semantics, idempotency."""
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from screener.edgar_archive import EdgarArchive
from screener.features import KEY_13F, FeatureConfig, PinnedFeatureEngine
from screener.sec13f_bulk import (aggregate_cusips, cusip_aggregate,
                                  ingest_bulk_zip, load_mapping_cusips,
                                  sync_historical_cusips)
from screener.storage import SecurityRegistry, connect
from screener.storage.clock import FakeClock

SUB_H = "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT"
COV_H = ("ACCESSION_NUMBER\tREPORTCALENDARORQUARTER\tISAMENDMENT\t"
         "AMENDMENTNO\tAMENDMENTTYPE")
INFO_H = ("ACCESSION_NUMBER\tINFOTABLE_SK\tNAMEOFISSUER\tTITLEOFCLASS\t"
          "CUSIP\tFIGI\tVALUE\tSSHPRNAMT\tSSHPRNAMTTYPE\tPUTCALL\t"
          "INVESTMENTDISCRETION\tOTHERMANAGER\tVOTING_AUTH_SOLE\t"
          "VOTING_AUTH_SHARED\tVOTING_AUTH_NONE")
AAPL, OKE_OLD, OKE_NEW, JUNK = "037833100", "682680103", "30609A109", \
    "999999999"


def make_zip(path, subs, covers, infos):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("SUBMISSION.tsv", SUB_H + "\n" + "\n".join(subs) + "\n")
        z.writestr("COVERPAGE.tsv", COV_H + "\n" + "\n".join(covers) + "\n")
        z.writestr("INFOTABLE.tsv", INFO_H + "\n" + "\n".join(infos) + "\n")
    return path


def sub(acc, filed, form, cik, period):
    return f"{acc}\t{filed}\t{form}\t{cik:010d}\t{period}"


def cover(acc, period, amend_type=""):
    return f"{acc}\t{period}\t{'Y' if amend_type else 'N'}\t" \
           f"{'1' if amend_type else ''}\t{amend_type}"


def info(acc, cusip, shares=100, putcall="", share_type="SH", figi=""):
    return (f"{acc}\t1\tISSUER\tCOM\t{cusip}\t{figi}\t1000\t{shares}\t"
            f"{share_type}\t{putcall}\tSOLE\t\t{shares}\t0\t0")


def epoch(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


class BulkIngestTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(epoch("2026-12-21"))
        self.conn = connect(":memory:")
        self.tmp = Path(tempfile.mkdtemp())
        self.archive = EdgarArchive(self.conn, self.clock,
                                    raw_dir=self.tmp / "raw")
        self.registry = SecurityRegistry(self.conn, self.clock)
        self.ids = self.registry.sync(
            [{"symbol": "AAPL", "cusip": AAPL},
             {"symbol": "OKE", "cusip": OKE_NEW},
             {"symbol": "VYLR"}],
            {"AAPL": {"cik": 320193}, "OKE": {"cik": 1039684},
             "VYLR": {"cik": 999999}})
        # Q2 window: managers 1,2 hold AAPL; 1 holds OKE(old cusip);
        # manager 3 notice only; manager 4 restates away AAPL;
        # manager 5 unknown-type amendment (quarantine);
        # junk-cusip + put + zero-share rows must not count.
        self.q2 = make_zip(
            self.tmp / "q2.zip",
            [sub("A1", "10-AUG-2026", "13F-HR", 1, "30-JUN-2026"),
             sub("A2", "10-AUG-2026", "13F-HR", 2, "30-JUN-2026"),
             sub("A3", "10-AUG-2026", "13F-NT", 3, "30-JUN-2026"),
             sub("A3A", "20-AUG-2026", "13F-NT/A", 3, "30-JUN-2026"),
             sub("A4", "10-AUG-2026", "13F-HR", 4, "30-JUN-2026"),
             sub("A4A", "25-AUG-2026", "13F-HR/A", 4, "30-JUN-2026"),
             sub("A5", "10-AUG-2026", "13F-HR", 5, "30-JUN-2026"),
             sub("A5A", "25-AUG-2026", "13F-HR/A", 5, "30-JUN-2026"),
             sub("AX", "10-AUG-2026", "13F-HR", 9, "31-MAR-2026")],
            [cover("A1", "30-JUN-2026"), cover("A2", "30-JUN-2026"),
             cover("A3", "30-JUN-2026"),
             cover("A3A", "30-JUN-2026", "RESTATEMENT"),
             cover("A4", "30-JUN-2026"),
             cover("A4A", "30-JUN-2026", "RESTATEMENT"),
             cover("A5", "30-JUN-2026"),
             cover("A5A", "30-JUN-2026", "SOMETHING ELSE"),
             cover("AX", "31-MAR-2026")],
            [info("A1", AAPL), info("A1", OKE_OLD), info("A1", JUNK),
             info("A2", AAPL), info("A2", AAPL, shares=0),
             info("A2", AAPL, putcall="Put"),
             info("A4", AAPL), info("A4A", JUNK),
             info("A5", AAPL), info("A5A", AAPL),
             info("AX", AAPL)])
        # Q3 window: managers 1,2,4 hold AAPL (4 back), 1 holds
        # OKE(new); manager 6 adds-new-holdings supplement for AAPL;
        # late Q2 original from manager 7 filed in Q3 window.
        self.q3 = make_zip(
            self.tmp / "q3.zip",
            [sub("B1", "10-NOV-2026", "13F-HR", 1, "30-SEP-2026"),
             sub("B2", "10-NOV-2026", "13F-HR", 2, "30-SEP-2026"),
             sub("B4", "10-NOV-2026", "13F-HR", 4, "30-SEP-2026"),
             sub("B6", "10-NOV-2026", "13F-HR", 6, "30-SEP-2026"),
             sub("B6A", "20-NOV-2026", "13F-HR/A", 6, "30-SEP-2026"),
             sub("L7", "15-OCT-2026", "13F-HR", 7, "30-JUN-2026")],
            [cover("B1", "30-SEP-2026"), cover("B2", "30-SEP-2026"),
             cover("B4", "30-SEP-2026"), cover("B6", "30-SEP-2026"),
             cover("B6A", "30-SEP-2026", "NEW HOLDINGS"),
             cover("L7", "30-JUN-2026")],
            [info("B1", AAPL), info("B1", OKE_NEW), info("B2", AAPL),
             info("B4", AAPL), info("B6", JUNK), info("B6A", AAPL),
             info("L7", AAPL)])
        self.scope = {AAPL, OKE_OLD, OKE_NEW}

    def ingest(self):
        s2 = ingest_bulk_zip(self.conn, self.clock, self.q2,
                             ["2026-06-30", "2026-09-30"],
                             cusips=self.scope, raw_dir=self.tmp / "raw")
        s3 = ingest_bulk_zip(self.conn, self.clock, self.q3,
                             ["2026-06-30", "2026-09-30"],
                             cusips=self.scope, raw_dir=self.tmp / "raw")
        return s2, s3

    def test_ingest_scope_amendments_and_idempotency(self):
        s2, s3 = self.ingest()
        self.assertEqual(s2["filingsIngested"], 8)  # Mar period excluded
        self.assertEqual(s3["byPeriod"]["2026-06-30"]["filings"], 1)
        stats = self.archive.stats()
        self.assertEqual(stats["filingsByForm"]["13F-HR"]["parsed"], 9)
        # junk-cusip rows filtered by scope; put/zero rows kept raw
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM holdings_13f WHERE cusip=?",
            (JUNK,)).fetchone()[0]
        self.assertEqual(rows, 0)
        before = self.conn.execute(
            "SELECT COUNT(*) FROM holdings_13f").fetchone()[0]
        self.ingest()  # idempotent re-ingest
        after = self.conn.execute(
            "SELECT COUNT(*) FROM holdings_13f").fetchone()[0]
        self.assertEqual(before, after)
        # raw ZIP archived content-addressed + watermark recorded
        self.assertTrue(self.archive.raw.verify(s2["zipSha256"]))
        wm = self.archive.watermark("sec13f_bulk", "2026-09-30")
        self.assertEqual(json.loads(wm["detail"])["zipSha256"],
                         s3["zipSha256"])

    def test_effective_view_semantics(self):
        self.ingest()
        view = self.archive.holdings_13f_view(
            "2026-06-30", cusip=AAPL, prior_period=None)
        data = view["data"]
        # holders: 1,2 + late 7; 4 restated away, 5 quarantined,
        # 3 notice-only (NT/A does not create empty portfolio)
        self.assertEqual(data["managerCount"], 3)
        self.assertEqual(data["managersQuarantined"], 1)
        self.assertEqual(data["managersNoticeOnly"], 1)
        # point-in-time: before late filing + amendments (2026-08-15)
        early = self.archive.holdings_13f_view(
            "2026-06-30", cutoff="2026-08-15", cusip=AAPL)
        self.assertEqual(early["data"]["managerCount"], 4)  # 1,2,4,5

    def test_feature_delta_historical_cusip_and_unknown(self):
        self.ingest()
        added = sync_historical_cusips(
            self.conn, self.clock,
            {"OKE": {"cusips": [OKE_OLD, OKE_NEW], "figi": None}},
            self.registry, "2026-06-30", "2026-09-30")
        self.assertEqual(added, {"OKE": [OKE_OLD]})
        engine = PinnedFeatureEngine(
            self.conn, self.clock, archive=self.archive,
            config=FeatureConfig(min_panel_managers=2,
                                 max_quarantine_ratio=0.5))
        rows = [{"symbol": s, "securityId": self.ids[s]}
                for s in ("AAPL", "OKE", "VYLR")]
        per, summary = engine.compute(rows)
        aapl = per[self.ids["AAPL"]][KEY_13F]
        # panel = managers effective both quarters {1,2,4}
        # (5 quarantined Q2, 6/7 single-quarter, 3 notice)
        self.assertEqual(aapl["evidence"]["comparablePanelManagers"], 3)
        self.assertEqual(aapl["evidence"]["panelPriorManagerCount"], 2)
        self.assertEqual(aapl["evidence"]["panelManagerCount"], 3)
        self.assertEqual((aapl["outcome"], aapl["value"]), ("pass", 1))
        self.assertEqual(aapl["canSlimI"], "unknown_non_blocking")
        oke = per[self.ids["OKE"]][KEY_13F]
        self.assertEqual(oke["evidence"]["panelPriorManagerCount"], 1)
        self.assertEqual(oke["evidence"]["panelManagerCount"], 1)
        self.assertEqual(oke["outcome"], "fail")  # delta 0, descriptive
        vylr = per[self.ids["VYLR"]][KEY_13F]
        self.assertEqual(vylr["reason"], "no_cusip_figi_mapping")

    def test_market_wide_ingest_and_cusip_aggregate(self):
        # H0: cusips=None keeps every CUSIP, incl. non-universe junk.
        for z in (self.q2, self.q3):
            summary = ingest_bulk_zip(
                self.conn, self.clock, z,
                ["2026-06-30", "2026-09-30"], cusips=None,
                raw_dir=self.tmp / "raw")
            self.assertEqual(summary["cusipScope"], "all")
        junk = self.conn.execute(
            "SELECT COUNT(*) FROM holdings_13f WHERE cusip=?",
            (JUNK,)).fetchone()[0]
        self.assertEqual(junk, 3)  # A1, A4A restatement, B6
        # H1 aggregate: same effective/panel semantics as features.
        agg = aggregate_cusips(self.conn, self.clock)
        self.assertEqual(agg["periodOfReport"], "2026-09-30")
        self.assertEqual(agg["priorPeriodOfReport"], "2026-06-30")
        self.assertEqual(agg["comparablePanelManagers"], 3)
        self.assertEqual(agg["cusips"], 4)  # AAPL, OKE old+new, junk
        aapl = cusip_aggregate(self.conn, AAPL)
        self.assertEqual(aapl["manager_count"], 4)       # 1,2,4,6
        self.assertEqual(aapl["prior_manager_count"], 3)  # 1,2,7
        self.assertEqual(aapl["panel_manager_count"], 3)
        self.assertEqual(aapl["panel_prior_manager_count"], 2)
        self.assertEqual(aapl["panel_delta"], 1)
        junk_agg = cusip_aggregate(self.conn, JUNK)
        self.assertEqual(junk_agg["manager_count"], 1)        # 6
        self.assertEqual(junk_agg["prior_manager_count"], 2)  # 1,4
        self.assertEqual(junk_agg["panel_delta"], -2)
        # prior-only CUSIP kept as a real exit, not dropped
        oke_old = cusip_aggregate(self.conn, OKE_OLD)
        self.assertEqual(oke_old["manager_count"], 0)
        self.assertEqual(oke_old["prior_manager_count"], 1)
        self.assertEqual(agg["cusipsPriorOnly"], 1)
        # re-aggregate replaces, never duplicates (deterministic cutoff)
        aggregate_cusips(self.conn, self.clock)
        n = self.conn.execute(
            "SELECT COUNT(*) FROM holdings_13f_cusip_agg").fetchone()[0]
        self.assertEqual(n, 4)
        # aggregate agrees with the pinned-feature evidence for AAPL
        engine = PinnedFeatureEngine(
            self.conn, self.clock, archive=self.archive,
            config=FeatureConfig(min_panel_managers=2,
                                 max_quarantine_ratio=0.5))
        per, _ = engine.compute(
            [{"symbol": "AAPL", "securityId": self.ids["AAPL"]}])
        ev = per[self.ids["AAPL"]][KEY_13F]["evidence"]
        self.assertEqual(ev["managerCount"], aapl["manager_count"])
        self.assertEqual(ev["panelDelta"], aapl["panel_delta"])

    def test_mapping_loader_panel_shape(self):
        path = self.tmp / "map.json"
        path.write_text(json.dumps({"tickers": {
            "OKE": {"cusip2026Q2": OKE_OLD, "cusip2026Q3": OKE_NEW,
                    "figi": "BBG024TZWVS6"},
            "AAPL": {"cusip2026Q2": AAPL, "cusip2026Q3": AAPL}}}))
        cusips, per_ticker = load_mapping_cusips(path)
        self.assertEqual(cusips, {AAPL, OKE_OLD, OKE_NEW})
        self.assertEqual(per_ticker["OKE"]["cusips"], [OKE_OLD, OKE_NEW])


if __name__ == "__main__":
    unittest.main()
