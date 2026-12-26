"""Ownership next: distribution, N-CEN/ADV mapping, conflict
pack, I v2 shadow, Yahoo demotion. Fixtures only, no network.
I v1 files are never touched by these modules."""
import io
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from screener import adviser_mapping as AM
from screener import conflict_audit_pack as CAP
from screener import i_v2_shadow as V2
from screener.ownership_distribution import (
    build_distribution, summarize)
from screener.providers.yahoo_holders import HoldersService
from screener.storage import connect
from screener.storage.clock import FakeClock

CLOCK = lambda: 1_800_000_000.0  # noqa: E731


def ticker(symbol, pct=None, approx=None, holders=100,
           status="known", reason=None, tier="strict_exact"):
    return {"symbol": symbol, "status": status, "reason": reason,
            "flags": (["reported_shares_over_100pct_of_outstanding"]
                      if pct and pct > 1 else []),
            "concentration": {"status": "known",
                              "holderCount": holders,
                              "totalReportedShares": 1000.0,
                              "top10PctReported": 0.5,
                              "hhi": 0.04,
                              "effectiveHolders": 25.0},
            "institutionalPct": pct,
            "institutionalPctApprox": approx,
            "denominator": {"status": "known",
                            "denominatorTier": tier,
                            "ageDays": 0,
                            "sharesOutstanding": 1000.0}}


class DistributionTests(unittest.TestCase):
    def test_over100_excluded_not_clamped(self):
        payload = {
            "runId": "own-x", "periodOfReport": "2026-09-30",
            "cutoffAt": "2026-11-30T00:00:00+00:00",
            "tickers": {
                "AAA": ticker("AAA", pct=0.5, holders=10),
                "BBB": ticker("BBB", pct=0.7, holders=20),
                "CCC": ticker("CCC", pct=1.2, holders=30),
                "DDD": ticker("DDD", approx=1.1, holders=40,
                              tier="approx_preceding_8_30d"),
                "EEE": ticker("EEE", approx=0.6, holders=50,
                              tier="approx_preceding_8_30d"),
                "FFF": ticker("FFF", status="unknown",
                              reason="no_cusip_figi_mapping")}}
        out = build_distribution(payload)
        self.assertEqual(out["disposition"]["universe"], 6)
        self.assertEqual(out["disposition"]["known"], 5)
        self.assertEqual(out["disposition"]["unknown"], 1)
        strict = out["institutionalPctStrict"]
        self.assertEqual((strict["n"], strict["mainN"],
                          strict["over100Count"]), (3, 2, 1))
        self.assertAlmostEqual(strict["mainStats"]["median"], 0.6)
        self.assertEqual(strict["mainStats"]["max"], 0.7)
        self.assertEqual(
            [s["symbol"] for s in strict["over100Symbols"]],
            ["CCC"])
        self.assertIn("never clamped", strict["over100Reason"])
        approx = out["institutionalPctApprox8_30d"]
        self.assertEqual((approx["n"], approx["mainN"],
                          approx["over100Count"]), (2, 1, 1))
        self.assertEqual(out["holderCount"]["stats"]["n"], 5)
        self.assertFalse(out["gatesCanSlimI"])

    def test_summarize_quantiles(self):
        s = summarize([1, 2, 3, 4])
        self.assertEqual(s["median"], 2.5)
        self.assertEqual(s["q1"], 1.75)


def make_zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return str(path)


class AdviserMappingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.conn = connect(str(self.tmp / "t.db"))

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_exact_chain_only_no_name_guessing(self):
        conn = self.conn
        conn.execute("INSERT INTO manager_dimension VALUES "
                     "(111,'2026-09-30','Exact Adviser LLC','t',"
                     "NULL,0)")
        conn.execute("INSERT INTO manager_dimension VALUES "
                     "(222,'2026-09-30','Name Twin LLC','t',NULL,0)")
        conn.executemany(
            "INSERT INTO nport_series VALUES (?,?,?,?,?,?,0)",
            [("S1", 999, "Trust", "Index Fund", "unclassified", None),
             ("S2", 999, "Trust", "Other Fund", "unclassified", None),
             ("S3", 999, "Trust", "Twin Fund", "unclassified", None)])
        ncen = make_zip(self.tmp / "ncen.zip", {
            "SUBMISSION.tsv":
                "ACCESSION_NUMBER\tCIK\tFILING_DATE\t"
                "REPORT_ENDING_PERIOD\tSUBMISSION_TYPE\n"
                "ACC1\t0000000999\t01-OCT-2026\t31-JUL-2026\tN-CEN\n",
            "FUND_REPORTED_INFO.tsv":
                "FUND_ID\tSERIES_ID\tIS_INDEX\tFUND_NAME\n"
                "ACC1_0000000999_S1\tS1\tY\tIndex Fund\n"
                "ACC1_0000000999_S2\tS2\t\tOther Fund\n"
                "ACC1_0000000999_S3\tS3\t\tTwin Fund\n",
            "ADVISER.tsv":
                "FUND_ID\tADVISER_TYPE\tADVISER_NAME\tFILE_NUM\t"
                "CRD_NUM\tADVISER_LEI\tADVISOR_TERMINATED_DATE\n"
                "ACC1_0000000999_S1\tAdvisor\tExact Adviser LLC\t"
                "801-1\t1\tLEI1\t\n"
                "ACC1_0000000999_S2\tAdvisor\tNo Cik LLC\t801-2\t"
                "2\t\t\n"
                # Name matches manager 222 exactly, but ADV has
                # no CIK: must NOT map by name.
                "ACC1_0000000999_S3\tAdvisor\tName Twin LLC\t"
                "801-3\t3\t\t\n"})
        adv = make_zip(self.tmp / "adv.zip", {
            "roster.csv":
                "SEC#,Organization CRD#,CIK#,Total number of CIK "
                "numbers,Firm Type,SEC Current Status,Latest ADV "
                "Filing Date,Primary Business Name\n"
                "801-1,1,0000000111,1,Registered,Approved,"
                "2026-03-01,Exact Adviser LLC\n"
                "801-2,2,, ,Registered,Approved,2026-03-01,"
                "No Cik LLC\n"
                "801-3,3,,,Registered,Approved,2026-03-01,"
                "Name Twin LLC\n"})
        out = AM.build_adviser_mapping(conn, CLOCK, [ncen], [adv])
        self.assertEqual(out["mappedSeries"], 1)
        self.assertEqual(out["mappedManagers"], 1)
        self.assertEqual(out["mappedSeriesNcenIsIndexY"], 1)
        self.assertEqual(out["mandateEvidenceGenerated"], 0)
        rows = dict(conn.execute(
            "SELECT series_id,mapping_status FROM "
            "adviser_series_edges").fetchall())
        self.assertEqual(rows["S1"], "mapped_exact_cik")
        self.assertEqual(rows["S2"], "adv_no_cik")
        self.assertEqual(rows["S3"], "adv_no_cik")

    def test_classify_multi_cik_ambiguous(self):
        adv = {"801-9": {"secNum": "801-9", "cik": 111,
                         "cikCount": 3}}
        status, cik, _ = AM.classify_edge(
            {"fileNum": "801-9"}, adv, {111})
        self.assertEqual(status, "adv_multi_cik_ambiguous")
        self.assertIsNone(cik)


class ConflictPackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.conn = connect(str(self.tmp / "t.db"))

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_pack_blinded_internal_separate_human_untouched(self):
        conn = self.conn
        payload = {
            "symbol": "AAA", "status": "known",
            "periodOfReport": "2026-09-30",
            "institutionalPct": 1.2,
            "institutionalPctApprox": None,
            "concentration": {"holderCount": 10,
                              "totalReportedShares": 1200000.0,
                              "top10PctReported": 0.5},
            "denominator": {"status": "known",
                            "denominatorTier": "strict_exact",
                            "sharesOutstanding": 1000000.0},
            "changes": {"status": "known", "new": 5,
                        "adding": 5, "trimming": 1, "exit": 1,
                        "unchanged": 3, "newShares": 100.0,
                        "addDeltaShares": 100.0,
                        "trimDeltaShares": -10.0,
                        "exitShares": 10.0,
                        "netDeltaShares": 180.0,
                        "conflictFlag": True},
            "qualityFinding": {"state": "material_conflict",
                               "materialConflict": True},
            "trend4q": {"holderCounts": [8, 9, 10, 10]}}
        conn.execute(
            "INSERT INTO ownership_runs VALUES "
            "('own-x','v','2026-09-30','2026-06-30',0,1,'{}','h',0)")
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(ownership_results)")]
        values = {"run_id": "own-x", "security_id": "SEC1",
                  "symbol": "AAA", "status": "known",
                  "payload_json": json.dumps(payload)}
        conn.execute(
            f"INSERT INTO ownership_results ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})",
            [values.get(c, 0) for c in cols])
        conn.execute(
            "INSERT INTO conflict_audit_sample VALUES "
            "('own-x','AAA','material_conflict_v2',1,'{}',NULL,0)")
        pack_path = self.tmp / "pack.json"
        internal_path = self.tmp / "internal.json"
        out = CAP.build_pack(conn, CLOCK, str(pack_path),
                             str(internal_path))
        self.assertEqual(out["humanLabelsReturned"], 0)
        pack_items = json.dumps(
            json.loads(pack_path.read_text())["items"])
        self.assertNotIn("material_conflict_v2", pack_items)
        self.assertNotIn("qualityFinding", pack_items)
        self.assertNotIn("conflictFlag", pack_items)
        internal = json.loads(internal_path.read_text())
        self.assertEqual(internal["labelKind"],
                         "internal_rule_not_human")
        self.assertEqual(
            internal["labels"]["AAA"]["materialityAxis"],
            "material")
        self.assertEqual(internal["labels"]["AAA"]["causeAxis"],
                         "denominator_over100")
        label = conn.execute(
            "SELECT label FROM conflict_audit_sample").fetchone()[0]
        self.assertIsNone(label)


class IV2ShadowTests(unittest.TestCase):
    def test_evaluate_candidate(self):
        self.assertEqual(
            V2.evaluate_candidate([(100, 110, 500),
                                   (110, 120, 500)])[0], "pass")
        self.assertEqual(
            V2.evaluate_candidate([(100, 110, 500),
                                   (110, 111, 500)])[0], "fail")
        self.assertEqual(
            V2.evaluate_candidate([None, (110, 120, 500)])[0],
            "unknown")
        # v1 thresholds unchanged: H1<20 never passes
        self.assertFalse(V2.broadening(1, 19))
        self.assertTrue(V2.broadening(100, 105))


class YahooDemotionTests(unittest.TestCase):
    def test_zero_routine_by_default_and_cancel(self):
        conn = connect(":memory:")
        svc = HoldersService(conn, FakeClock(),
                             transport=object())
        out = svc.schedule(["AAPL", "MSFT"])
        self.assertEqual(out["status"], "routine_yahoo_disabled")
        self.assertEqual(out["enqueued"], 0)
        self.assertEqual(svc.jobs.active_count(), 0)
        out = svc.schedule(["AAPL"], allow_routine=True)
        self.assertEqual(out["enqueued"], 1)
        cancelled = svc.cancel_pending_routine_jobs()
        self.assertEqual(cancelled["cancelledPending"], 1)
        self.assertFalse(cancelled["workerRun"])
        self.assertEqual(svc.jobs.active_count(), 0)
        conn.close()


if __name__ == "__main__":
    unittest.main()
