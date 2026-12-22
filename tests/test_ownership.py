"""Ownership Phase 0-2 + mandate proxy tests (2026-12-22).

Invariants under test: separate evidence blocks, no composite
score; mandate labels only from valid N-PORT evidence (broad book
never passive); double-count guard reconciles; denominator
exact/<=7d-preceding/multi-class rules; I v1 untouched.
"""
import io
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from screener import ownership as OWN
from screener.edgar_archive import _epoch
from screener.institutional import evaluate_i
from screener.storage import connect

CUTOFF = _epoch("2026-11-30")
PERIOD = "2026-09-30"


def evidence(**kw):
    base = {"manager_cik": 1, "mandate_source": "nport",
            "nport_period_end": "2026-09-30",
            "nport_filed_date": "2026-11-15",
            "passive_aum_share": 0.95, "coverage_ratio": 0.9}
    base.update(kw)
    return base


class MandateTest(unittest.TestCase):
    def test_no_evidence_is_unknown_never_guessed(self):
        out = OWN.classify_mandate(None, PERIOD, CUTOFF)
        self.assertEqual(out["mandateContext"], "mandate_unknown")
        self.assertEqual(out["reason"], "no_nport_mandate_evidence")

    def test_thresholds_090_010(self):
        for share, want in ((0.90, "known_passive"),
                            (0.95, "known_passive"),
                            (0.10, "known_active"),
                            (0.05, "known_active"),
                            (0.50, "known_mixed")):
            out = OWN.classify_mandate(
                evidence(passive_aum_share=share), PERIOD, CUTOFF)
            self.assertEqual(out["mandateContext"], want, share)

    def test_coverage_staleness_and_pit_fail_closed(self):
        cases = [
            (evidence(coverage_ratio=0.79),
             "nport_coverage_below_0.80"),
            (evidence(nport_period_end="2026-03-31"),
             "nport_evidence_stale_over_180d"),
            (evidence(nport_filed_date="2026-12-15"),
             "nport_evidence_not_knowable_at_cutoff"),
            (evidence(nport_period_end="2026-12-31"),
             "nport_period_after_13f_period"),
        ]
        for ev, reason in cases:
            out = OWN.classify_mandate(ev, PERIOD, CUTOFF)
            self.assertEqual(out["mandateContext"], "mandate_unknown")
            self.assertEqual(out["reason"], reason)


class BlocksTest(unittest.TestCase):
    def test_concentration_top_hhi_effective(self):
        conc = OWN.concentration_block(
            {1: 50, 2: 30, 3: 20}, {1: "Alpha", 2: "Beta"},
            {"sharesOutstanding": 200})
        self.assertEqual(conc["holderCount"], 3)
        self.assertAlmostEqual(conc["top1PctReported"], 0.5)
        self.assertAlmostEqual(conc["top5PctReported"], 1.0)
        self.assertAlmostEqual(conc["hhi"], 0.38)
        self.assertAlmostEqual(conc["effectiveHolders"], 1 / 0.38)
        self.assertEqual(conc["topHolders"][0]["name"], "Alpha")
        self.assertAlmostEqual(
            conc["topHolders"][0]["pctOutstanding"], 0.25)

    def test_concentration_empty_is_unknown(self):
        conc = OWN.concentration_block({})
        self.assertEqual(conc["status"], "unknown")
        self.assertIsNone(conc["hhi"])

    def test_changes_deadband_and_conflict(self):
        panel = set(range(1, 41))
        prior = {m: 100 for m in range(1, 21)}
        current = {}
        for m in range(1, 9):       # 8 adding (+20%)
            current[m] = 120
        for m in range(9, 17):      # 8 trimming (-20%)
            current[m] = 80
        current[17] = 103           # unchanged within deadband
        # 18,19,20 exit; 21..24 new
        for m in range(21, 25):
            current[m] = 50
        out = OWN.changes_block(current, prior, panel)
        self.assertEqual((out["new"], out["adding"], out["trimming"],
                          out["exit"], out["unchanged"]),
                         (4, 8, 8, 3, 1))
        self.assertTrue(out["conflictFlag"])  # 12 up vs 11 down
        self.assertEqual(out["conflictEvidence"]["activeChangers"], 23)

    def test_changes_no_conflict_when_one_sided(self):
        panel = set(range(1, 30))
        out = OWN.changes_block({m: 200 for m in range(1, 20)},
                                {m: 100 for m in range(1, 20)}, panel)
        self.assertFalse(out["conflictFlag"])

    def test_mandate_rollup_double_count_and_broad_book(self):
        shares = {1: 60, 2: 40}
        mandate = {1: {"mandateContext": "mandate_unknown"},
                   2: {"mandateContext": "known_active"}}
        breadth = {1: 3000, 2: 100}   # manager 1 broad but unknown
        out = OWN.mandate_rollup(shares, mandate, breadth)
        self.assertTrue(out["doubleCountGuard"]["reconciles"])
        self.assertEqual(
            out["buckets"]["mandate_unknown"]["shares"], 60)
        self.assertEqual(out["buckets"]["known_passive"]["shares"], 0)
        self.assertEqual(out["broadBookBadge"]["managers"], 1)
        self.assertIn("never passive", out["broadBookBadge"]["rule"])
        self.assertNotIn("composite", json.dumps(out).lower())


class DenominatorTest(unittest.TestCase):
    def fact(self, **kw):
        base = {"taxonomy": "us-gaap",
                "concept": "CommonStockSharesOutstanding",
                "period_end": PERIOD, "val": 1000,
                "filed_at": _epoch("2026-11-01"),
                "accession": "a1", "form": "10-Q"}
        base.update(kw)
        return base

    def test_exact_preferred_over_preceding(self):
        out = OWN.select_denominator(
            [self.fact(period_end="2026-09-26", val=900),
             self.fact()], PERIOD, CUTOFF)
        self.assertEqual(out["sharesOutstanding"], 1000)
        self.assertFalse(out["approximate"])

    def test_preceding_within_7d_labelled(self):
        out = OWN.select_denominator(
            [self.fact(period_end="2026-09-26")], PERIOD, CUTOFF)
        self.assertEqual(out["status"], "known")
        self.assertTrue(out["approximate"])

    def test_stale_later_and_unfiled_rejected(self):
        # P2: 10d prior is the labelled approx tier, never strict.
        out = OWN.select_denominator(
            [self.fact(period_end="2026-09-20")], PERIOD, CUTOFF)
        self.assertEqual(out["denominatorTier"],
                         "approx_preceding_8_30d")
        self.assertEqual(out["ageDays"], 10)
        for facts in (
                [self.fact(period_end="2026-08-20")],   # >30d prior
                [self.fact(period_end="2026-10-23")],   # cover-page later
                [self.fact(filed_at=_epoch("2026-12-15"))]):  # PIT
            out = OWN.select_denominator(facts, PERIOD, CUTOFF)
            self.assertEqual(out["status"], "unknown")

    def test_multi_class_and_conflict_unknown(self):
        out = OWN.select_denominator([self.fact()], PERIOD, CUTOFF,
                                     multi_class=True)
        self.assertIn("multi_class", out["reason"])
        out = OWN.select_denominator(
            [self.fact(), self.fact(val=1100, accession="a2")],
            PERIOD, CUTOFF)
        self.assertIn("conflicting", out["reason"])


class MaterializeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "t.db")
        self.clock = lambda: CUTOFF
        c = self.conn
        c.execute("INSERT INTO securities VALUES "
                  "(1,'SEC000001','Acme',111,0,0)")
        c.execute("INSERT INTO securities VALUES "
                  "(2,'SEC000002','NoCusip Co',222,0,0)")
        for sid, ticker, cusip in (("SEC000001", "ACME", "123456789"),
                                   ("SEC000002", "NOCU", None)):
            c.execute("INSERT INTO security_identifiers VALUES "
                      "(?,'ticker',?,0,NULL)", (sid, ticker))
            if cusip:
                c.execute("INSERT INTO security_identifiers VALUES "
                          "(?,'cusip',?,0,NULL)", (sid, cusip))
        # Aggregate slice identity (materialize keys off it).
        c.execute(
            "INSERT INTO holdings_13f_cusip_agg VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (PERIOD, "2026-06-30", CUTOFF, "123456789", None,
             2, 2, 2, 2, 0, 2, 2, 2, 0, 0, 2, 2, CUTOFF))
        filings = [
            ("acc-cur-1", 1, PERIOD), ("acc-cur-2", 2, PERIOD),
            ("acc-pri-1", 1, "2026-06-30"),
            ("acc-pri-2", 2, "2026-06-30")]
        for acc, cik, per in filings:
            c.execute(
                "INSERT INTO edgar_filings(accession,form,filer_cik,"
                "period_of_report,filed_at,parse_status,created_at,"
                "updated_at) VALUES (?, '13F-HR', ?, ?, ?, 'parsed',"
                "0,0)", (acc, cik, per, _epoch("2026-11-01")))
        holdings = [("acc-cur-1", 1, PERIOD, 600),
                    ("acc-cur-2", 2, PERIOD, 400),
                    ("acc-pri-1", 1, "2026-06-30", 500),
                    ("acc-pri-2", 2, "2026-06-30", 500)]
        for acc, cik, per, shares in holdings:
            c.execute(
                "INSERT INTO holdings_13f VALUES "
                "(?,?,?,'123456789',NULL,'ACME','COM',NULL,?,'SH',"
                "NULL,NULL,NULL,NULL,NULL)", (acc, cik, per, shares))
        c.execute("INSERT INTO manager_dimension VALUES "
                  "(1,?,'Alpha Capital','test',NULL,0)", (PERIOD,))
        c.execute(
            "INSERT INTO xbrl_facts VALUES (111,'us-gaap',"
            "'CommonStockSharesOutstanding','shares','',?,2000,"
            "'a1','10-Q','Q3',2026,?,NULL)",
            (PERIOD, _epoch("2026-11-01")))
        OWN.ingest_nport_evidence(c, self.clock, [evidence(
            manager_cik=2, passive_aum_share=0.05)])
        self.universe = [
            {"symbol": "ACME", "securityId": "SEC000001",
             "issuerCik": 111, "name": "Acme"},
            {"symbol": "NOCU", "securityId": "SEC000002",
             "issuerCik": 222, "name": "NoCusip Co"}]

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_materialize_read_export(self):
        out = OWN.materialize_ownership(
            self.conn, self.clock, universe=self.universe)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["counts"]["computed"], 1)
        self.assertEqual(out["counts"]["unknownNoCusip"], 1)
        read = OWN.read_ownership(self.conn, "ACME")
        result = read["result"]
        self.assertFalse(result["gatesCanSlimI"])
        self.assertAlmostEqual(result["institutionalPct"], 0.5)
        self.assertEqual(
            result["concentration"]["topHolders"][0]["name"],
            "Alpha Capital")
        self.assertEqual(
            result["mandate"]["buckets"]["known_active"]["shares"],
            400)
        self.assertEqual(
            result["mandate"]["buckets"]["mandate_unknown"]
            ["shares"], 600)
        self.assertTrue(
            result["mandate"]["doubleCountGuard"]["reconciles"])
        again = OWN.materialize_ownership(
            self.conn, self.clock, universe=self.universe)
        self.assertTrue(again["alreadyMaterialized"])
        export = OWN.export_payload(self.conn)
        self.assertEqual(set(export["tickers"]), {"ACME", "NOCU"})
        self.assertEqual(export["tickers"]["NOCU"]["status"],
                         "unknown")

    def test_dimension_extraction_from_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "SUBMISSION.tsv",
                "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\t"
                "PERIODOFREPORT\n"
                "acc-1\t01-NOV-2026\t13F-HR\t0000000007\t30-SEP-2026\n")
            zf.writestr(
                "COVERPAGE.tsv",
                "ACCESSION_NUMBER\tFILINGMANAGER_NAME\n"
                "acc-1\tGamma Partners LLC\n")
        path = Path(self.tmp.name) / "bulk.zip"
        path.write_bytes(buf.getvalue())
        out = OWN.extract_manager_dimension(
            self.conn, self.clock, zip_paths=[path],
            periods=[PERIOD])
        self.assertEqual(out["rows"], 1)
        name = self.conn.execute(
            "SELECT name FROM manager_dimension WHERE manager_cik=7"
        ).fetchone()[0]
        self.assertEqual(name, "Gamma Partners LLC")

    def test_i_v1_unchanged_by_ownership(self):
        # Ownership is diagnostic-only; the I evaluator contract
        # is exactly as before (boundaries from the I consensus).
        self.assertEqual(evaluate_i(
            h0=100, h1=105, cohort_resolved=100,
            cohort_reference=100)["outcome"], "pass")
        self.assertEqual(evaluate_i(
            h0=100, h1=104, cohort_resolved=100,
            cohort_reference=100)["outcome"], "fail")


if __name__ == "__main__":
    unittest.main()
