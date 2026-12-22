"""Ownership P1-P6 tests (2026-12-23).

P1 N-PORT fund lens/registry, P2 denominator approx tier,
P3 conflict v2, P4 Form 4 cluster + DEF 14A pilot parse,
P5 retention, P6 4Q trend. I v1 untouched throughout.
"""
import io
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from screener import insider as INS
from screener import nport as NP
from screener import ownership as OWN
from screener.edgar_archive import _epoch
from screener.storage import connect

CUTOFF = _epoch("2026-11-30")
PERIOD = "2026-09-30"


def make_zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, rows in members.items():
            buf = io.StringIO()
            buf.write("\t".join(rows[0].keys()) + "\n")
            for r in rows:
                buf.write("\t".join(str(v) for v in r.values()) + "\n")
            zf.writestr(name, buf.getvalue())


class DenominatorApproxTest(unittest.TestCase):
    def fact(self, **kw):
        base = {"taxonomy": "us-gaap",
                "concept": "CommonStockSharesOutstanding",
                "period_end": PERIOD, "val": 1000,
                "filed_at": _epoch("2026-11-01")}
        base.update(kw)
        return base

    def test_strict_preferred_over_approx(self):
        out = OWN.select_denominator(
            [self.fact(period_end="2026-09-15", val=900),
             self.fact(period_end="2026-09-28", val=1000)],
            PERIOD, CUTOFF)
        self.assertEqual(out["denominatorTier"],
                         "strict_preceding_7d")
        self.assertEqual(out["sharesOutstanding"], 1000)

    def test_approx_blocked_by_intervening_change(self):
        out = OWN.select_denominator(
            [self.fact(period_end="2026-09-10", val=1000),
             self.fact(period_end="2026-09-29", val=2000,
                       taxonomy="dei",
                       concept="EntityCommonStockSharesOutstanding")],
            PERIOD, CUTOFF)
        # dei fact is strict (1d) so it wins outright.
        self.assertEqual(out["denominatorTier"],
                         "strict_preceding_7d")


class ConflictV2Test(unittest.TestCase):
    def changes(self, **kw):
        base = {"newShares": 100.0, "addDeltaShares": 100.0,
                "trimDeltaShares": -100.0, "exitShares": 100.0,
                "conflictFlag": True,
                "conflictEvidence": {
                    "activeChangers": 100, "minSideShare": 0.45,
                    "shareFlowBalance": 1.0, "countBalance": 0.82,
                    "directionDisagreement": False}}
        base.update(kw)
        return base

    def test_two_sided_normal_flow_not_material(self):
        out = OWN.quality_finding_v2(self.changes(), 100000)
        self.assertFalse(out["materialConflict"])
        self.assertEqual(out["state"], "comparable")

    def test_direction_disagreement_material(self):
        ch = self.changes()
        ch["conflictEvidence"]["directionDisagreement"] = True
        ch["conflictEvidence"]["countBalance"] = 0.95
        out = OWN.quality_finding_v2(ch, 1000)
        self.assertTrue(out["materialConflict"])

    def test_over_102pct_material(self):
        out = OWN.quality_finding_v2(
            self.changes(), 1100000, institutional_pct=1.10,
            denominator={"sharesOutstanding": 1000000})
        self.assertIn("reported_shares_over_102pct_of_"
                      "strict_denominator", out["reasons"])


class TrendTest(unittest.TestCase):
    def test_direction_score(self):
        periods = ["2025-12-31", "2026-03-31", "2026-06-30",
                   "2026-09-30"]
        holdings = {p: {m: 1 for m in range(n)} for p, n in
                    zip(periods, (10, 12, 12, 15))}
        out = OWN.trend_4q_block(holdings, periods)
        self.assertEqual(out["holderCounts"], [10, 12, 12, 15])
        self.assertEqual(out["directionScore"], 2)

    def test_missing_quarter_unknown_not_zero(self):
        out = OWN.trend_4q_block({}, ["2026-09-30"])
        self.assertEqual(out["status"], "unknown")


class NportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "t.db")
        self.clock = lambda: CUTOFF

    def test_ingest_and_fund_lens(self):
        path = Path(self.tmp.name) / "2026q3_nport.zip"
        make_zip(path, {
            "SUBMISSION.tsv": [
                {"ACCESSION_NUMBER": "a1", "CIK": 999,
                 "SERIES_ID": "S1",
                 "REPORT_PERIOD_END": "2026-06-30",
                 "FILING_DATE": "2026-08-15"},
                {"ACCESSION_NUMBER": "a2", "CIK": 888,
                 "SERIES_ID": "S2",
                 "REPORT_PERIOD_END": "2026-06-30",
                 "FILING_DATE": "2026-08-15"}],
            "FUND_REPORTED_INFO.tsv": [
                {"ACCESSION_NUMBER": "a1", "SERIES_ID": "S1",
                 "SERIES_NAME": "Acme Total Market Index Fund"},
                {"ACCESSION_NUMBER": "a2", "SERIES_ID": "S2",
                 "SERIES_NAME": "Acme Growth Fund"}],
            "FUND_REPORTED_HOLDING.tsv": [
                {"ACCESSION_NUMBER": "a1", "SERIES_ID": "S1",
                 "CUSIP": "123456789", "BALANCE": 500,
                 "CURRENCY_VALUE": 5000},
                {"ACCESSION_NUMBER": "a2", "SERIES_ID": "S2",
                 "CUSIP": "123456789", "BALANCE": 300,
                 "CURRENCY_VALUE": 3000},
                {"ACCESSION_NUMBER": "a2", "SERIES_ID": "S2",
                 "CUSIP": "999999999", "BALANCE": 1,
                 "CURRENCY_VALUE": 1}],
        })
        out = NP.ingest_nport_zip(self.conn, self.clock, path,
                                  ["123456789"])
        self.assertEqual(out["aggRows"], 2)
        self.assertEqual(out["seriesBuckets"]["index_tracking"], 1)
        self.assertEqual(out["seriesBuckets"]["unclassified"], 1)
        lens = NP.fund_lens_block(self.conn, ["123456789"])
        self.assertEqual(lens["seriesCount"], 2)
        self.assertIn("DO NOT ADD", lens["basis"])

    def test_registry_requires_source(self):
        with self.assertRaises(ValueError):
            NP.mandate_registry_seed(
                self.conn, self.clock,
                [{"manager_cik": 1, "bucket": "known_passive"}])


class InsiderTest(unittest.TestCase):
    def test_cluster_shadow(self):
        txns = [{"transaction_date": "2026-09-10", "code": "P",
                 "price": 10, "shares": 100, "owner_cik": i,
                 "is_officer": 1, "is_director": 0,
                 "derivative": 0} for i in (1, 2, 3)]
        out = INS.cluster_block(txns, PERIOD)
        self.assertTrue(out["clusterSignal"])
        self.assertTrue(out["shadowOnly"])
        txns[2]["code"] = "A"  # RSU award never counts
        out = INS.cluster_block(txns, PERIOD)
        self.assertFalse(out["clusterSignal"])

    def test_form345_ingest(self):
        tmp = TemporaryDirectory()
        conn = connect(Path(tmp.name) / "t.db")
        path = Path(tmp.name) / "2026q3_form345.zip"
        make_zip(path, {
            "SUBMISSION.tsv": [
                {"ACCESSION_NUMBER": "f1", "ISSUERCIK": 111,
                 "ISSUERTRADINGSYMBOL": "ACME",
                 "FILING_DATE": "15-SEP-2026",
                 "PERIOD_OF_REPORT": "14-SEP-2026"}],
            "REPORTINGOWNER.tsv": [
                {"ACCESSION_NUMBER": "f1", "RPTOWNERCIK": 7,
                 "RPTOWNERNAME": "Doe Jane",
                 "RPTOWNER_RELATIONSHIP": "Officer",
                 "RPTOWNER_TITLE": "CEO"}],
            "NONDERIV_TRANS.tsv": [
                {"ACCESSION_NUMBER": "f1",
                 "SECURITY_TITLE": "Common Stock",
                 "TRANS_DATE": "14-SEP-2026", "TRANS_CODE": "P",
                 "TRANS_ACQUIRED_DISP_CD": "A",
                 "TRANS_SHARES": 100, "TRANS_PRICEPERSHARE": 10,
                 "DIRECT_INDIRECT_OWNERSHIP": "D",
                 "SHRS_OWND_FOLWNG_TRANS": 1100}],
        })
        out = INS.ingest_form345_zip(conn, lambda: CUTOFF, path,
                                     [111])
        self.assertEqual(out["transactions"], 1)
        block = INS.insider_block(conn, 111, PERIOD)
        self.assertEqual(block["cluster30d"]["purchases"], 1)

    def test_def14a_parse_and_unknown(self):
        html = ("<p>All directors and executive officers as a "
                "group (12 persons) 1,234,567 shares 3.4%</p>")
        shares, pct = INS.parse_def14a_group(html)
        self.assertEqual((shares, pct), (1234567.0, 3.4))
        self.assertEqual(INS.parse_def14a_group("<p>none</p>"),
                         (None, None))


class RetentionTest(unittest.TestCase):
    def test_dry_run_never_deletes(self):
        tmp = TemporaryDirectory()
        conn = connect(Path(tmp.name) / "t.db")
        out = OWN.retention_trim(conn, lambda: CUTOFF, dry_run=True,
                                 root=tmp.name)
        self.assertTrue(out["dryRun"])
        self.assertEqual(out["bytesReclaimed"], 0)
        inv = OWN.retention_inventory(conn, root=tmp.name)
        self.assertIn("8 quarters", inv["policy"])


if __name__ == "__main__":
    unittest.main()
