"""Sol H2-H5: reconciliation/backfill, denominators, Yahoo
scheduler-only containment, drills. Fixtures only, no network."""
import os
import unittest
import zipfile
from pathlib import Path
import tempfile

from screener import institutional_ops as OPS
from screener.edgar_archive import _epoch
from screener.providers.yahoo_holders import (
    HoldersService, display_fallback)
from screener.storage import connect
from screener.storage.clock import FakeClock

PAYLOAD = {"reportDate": "2026-09-30", "institutionsCount": 7809}


def filing(conn, accession, cik, period, form="13F-HR",
           amendment_type=None, status="parsed"):
    conn.execute(
        "INSERT INTO edgar_filings(accession,form,filer_cik,"
        "period_of_report,filed_at,amendment_type,parse_status,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (accession, form, cik, period, _epoch("2026-11-14"),
         amendment_type, status, 0, 0))


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.conn = connect(":memory:")

    def tearDown(self):
        self.conn.close()


class TestH2(Base):
    def test_quarter_periods_and_bulk_windows(self):
        self.assertEqual(
            OPS.quarter_periods("2026-09-30", 4),
            ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])
        self.assertEqual(OPS.bulk_window("2026-09-30")["file"],
                         "01sep2026-30nov2026_form13f.zip")
        # Q4 window crosses the year boundary
        w = OPS.bulk_window("2026-12-31")
        self.assertEqual(w["file"], "01dec2026-28feb2027_form13f.zip")
        self.assertTrue(w["url"].endswith(w["file"]))

    def test_backfill_plan_statuses(self):
        filing(self.conn, "a1", 1, "2026-09-30")
        self.conn.execute(
            "INSERT INTO coverage_watermarks VALUES "
            "('sec13f_bulk','2026-09-30','2026-11-30','ingested','{}',0)")
        filing(self.conn, "a2", 2, "2026-06-30")
        plan = OPS.backfill_plan(self.conn, "2026-09-30", quarters=8)
        self.assertEqual(len(plan["plan"]), 8)
        by = {p["period"]: p for p in plan["plan"]}
        self.assertEqual(by["2026-09-30"]["status"], "ingested")
        self.assertEqual(by["2026-06-30"]["status"], "partial")
        self.assertIn("2026-03-31", plan["missing"])
        self.assertIn("sec13f-ingest", by["2026-03-31"]["action"])

    def test_reconcile_missing_enqueues_backfill_degraded(self):
        filing(self.conn, "a1", 1, "2026-09-30")
        filing(self.conn, "extra", 9, "2026-09-30")
        out = OPS.reconcile(self.conn, self.clock, "2026-09-30",
                            {"a1", "a2", "a3"}, source="test-index")
        self.assertEqual(out["status"], "degraded")
        self.assertEqual(out["missing"], ["a2", "a3"])
        self.assertEqual(out["extra"], ["extra"])
        self.assertEqual(out["backfillJobsEnqueued"], 2)
        # idempotent: re-reconcile enqueues nothing new
        out2 = OPS.reconcile(self.conn, self.clock, "2026-09-30",
                             {"a1", "a2", "a3"}, source="test-index")
        self.assertEqual(out2["backfillJobsEnqueued"], 0)
        wm = self.conn.execute(
            "SELECT status, complete_through FROM coverage_watermarks "
            "WHERE dataset='sec13f_reconciliation'").fetchone()
        self.assertEqual(wm[0], "degraded")
        self.assertIsNone(wm[1])

    def test_reconcile_complete_and_zip_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "01sep2026-30nov2026_form13f.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr(
                    "SUBMISSION.tsv",
                    "ACCESSION_NUMBER\tSUBMISSIONTYPE\tCIK\t"
                    "PERIODOFREPORT\tFILING_DATE\n"
                    "a1\t13F-HR\t1\t30-SEP-2026\t14-NOV-2026\n"
                    "a2\t13F-NT\t2\t30-SEP-2026\t14-NOV-2026\n"
                    "a3\t13F-HR\t3\t30-JUN-2026\t14-AUG-2026\n")
            expected = OPS.expected_accessions_from_zip(
                zpath, "2026-09-30")
        self.assertEqual(expected, {"a1", "a2"})
        filing(self.conn, "a1", 1, "2026-09-30")
        filing(self.conn, "a2", 2, "2026-09-30", form="13F-NT")
        out = OPS.reconcile(self.conn, self.clock, "2026-09-30",
                            expected, source="bulk-zip")
        self.assertEqual(out["status"], "complete")
        self.assertEqual(out["usableRatio"], 1.0)


class TestH3(Base):
    def seed(self):
        for cik in (1, 2, 3):
            filing(self.conn, f"q3-{cik}", cik, "2026-09-30")
        for cik in (1, 2, 4):
            filing(self.conn, f"q2-{cik}", cik, "2026-06-30")
        # quarantined manager-period: unknown amendment, no base
        filing(self.conn, "q3-5a", 5, "2026-09-30",
               form="13F-HR/A", amendment_type="unknown")
        filing(self.conn, "q3-6nt", 6, "2026-09-30", form="13F-NT")
        self.conn.execute(
            "INSERT INTO securities(security_id,name,created_at,"
            "updated_at) VALUES ('SEC000001','A',0,0),"
            "('SEC000002','B',0,0)")
        self.conn.execute(
            "INSERT INTO security_identifiers VALUES "
            "('SEC000001','cusip','037833100',0,NULL)")
        for cusip, delta, prior, current in (
                ("037833100", 1, 1, 2), ("594918104", -1, 2, 1),
                ("02079K305", 0, 0, 1), ("30303M102", 0, 1, 0),
                ("67066G104", None, None, None)):
            self.conn.execute(
                "INSERT INTO holdings_13f_cusip_agg VALUES "
                "('2026-09-30','2026-06-30',0,?,NULL,?,?,?,?,?,3,3,2,0,0,"
                "10,10,0)",
                (cusip, current or 0, prior, current, prior, delta))

    def test_denominators_four_separate(self):
        self.seed()
        OPS.reconcile(self.conn, self.clock, "2026-09-30",
                      {"q3-1", "q3-2", "q3-3", "q3-5a", "q3-6nt"},
                      source="test")
        out = OPS.denominators(self.conn, self.clock,
                               cutoff="2026-12-01")
        d = out["denominators"]
        self.assertEqual(d["inventory"]["expectedAccessions"], 5)
        self.assertEqual(d["inventory"]["ratio"], 1.0)
        self.assertEqual(d["effectiveChains"]["effectiveManagers"], 3)
        self.assertEqual(d["effectiveChains"]["quarantinedManagers"], 1)
        self.assertEqual(d["effectiveChains"]["noticeManagers"], 1)
        self.assertAlmostEqual(d["effectiveChains"]["usableRatio"], 0.75)
        self.assertEqual(d["filingProgress"]["comparablePanelManagers"], 2)
        self.assertAlmostEqual(d["filingProgress"]["ratio"], 2 / 3)
        self.assertEqual(d["mappingOutput"]["securities"], 2)
        self.assertEqual(d["mappingOutput"]["withActiveCusip"], 1)
        self.assertEqual(d["mappingOutput"]["aggregateCusips"], 5)
        self.assertEqual(out["canSlimI"], "unknown_non_blocking")

    def test_comparison_categories(self):
        self.seed()
        out = OPS.denominators(self.conn, self.clock,
                               cutoff="2026-12-01")
        self.assertEqual(out["comparisons"],
                         {"broadening": 1, "narrowing": 1, "new": 1,
                          "exited": 1, "not_comparable": 1})
        # inventory honestly unknown without reconciliation
        self.assertIsNone(
            out["denominators"]["inventory"]["expectedAccessions"])


class StubTransport:
    def __init__(self):
        self.calls = []

    def fetch_holders(self, symbol):
        self.calls.append(symbol)
        return dict(PAYLOAD)


class TestH4(Base):
    def setUp(self):
        super().setUp()
        self.transport = StubTransport()
        self.svc = HoldersService(self.conn, self.clock, self.transport)

    def test_scheduler_spreads_cycle_and_skips_fresh(self):
        out = self.svc.schedule(["AAPL", "MSFT", "NVDA", "AAPL"],
                                cycle_days=7, allow_routine=True)
        self.assertEqual((out["symbols"], out["enqueued"]), (3, 3))
        run_ats = [r[0] for r in self.conn.execute(
            "SELECT next_attempt_at FROM jobs ORDER BY id")]
        self.assertEqual(run_ats[0], self.clock())
        self.assertAlmostEqual(run_ats[-1] - run_ats[0],
                               7 * 86400 * 2 / 3)
        # re-schedule: single-flight, nothing duplicated
        out = self.svc.schedule(["AAPL", "MSFT"], cycle_days=7, allow_routine=True)
        self.assertEqual(out["alreadyActive"], 2)
        # fresh cache is skipped by the scheduler
        self.svc.cache.put_ok("yahoo", "holders", "TSLA", PAYLOAD)
        out = self.svc.schedule(["TSLA"], cycle_days=7, allow_routine=True)
        self.assertEqual(out["skipped"], 1)
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM holders_schedule_runs").fetchone()[0]
        self.assertEqual(rows, 3)

    def test_schedule_universe_and_kill_switch(self):
        self.conn.execute(
            "INSERT INTO securities(security_id,created_at,updated_at) "
            "VALUES ('SEC000001',0,0),('SEC000002',0,0)")
        self.conn.executemany(
            "INSERT INTO security_identifiers VALUES "
            "(?,'ticker',?,0,NULL)",
            [("SEC000001", "AAPL"), ("SEC000002", "MSFT")])
        out = self.svc.schedule_universe(cycle_days=7, allow_routine=True)
        self.assertEqual(out["enqueued"], 2)
        os.environ["SCREENER_YAHOO_DISABLED"] = "1"
        try:
            out = self.svc.schedule(["NVDA"], allow_routine=True)
            self.assertEqual(out["status"], "disabled")
            self.assertEqual(self.svc.read("NVDA")["status"],
                             "unavailable")
        finally:
            del os.environ["SCREENER_YAHOO_DISABLED"]

    def test_display_fallback_contained(self):
        env = {"status": "stale", "data": PAYLOAD,
               "reportDate": "2026-09-30", "fetchedAt": 1}
        # never when SEC has an answer / is still filing / ambiguous
        for state in ("available", "verified_zero", "not_yet_complete",
                      "mapping_ambiguous", "not_applicable"):
            self.assertIsNone(display_fallback(
                state, env, deadline_passed=True))
        # not before deadline, not without permission
        self.assertIsNone(display_fallback("unavailable", env))
        self.assertIsNone(display_fallback(
            "unavailable", env, deadline_passed=True, permitted=False))
        out = display_fallback("unavailable", env, deadline_passed=True)
        self.assertFalse(out["mergedIntoSec"])
        self.assertEqual(
            out["displayFallback"]["holders"]["institutionsCount"], 7809)
        # Yahoo fallback itself is retained, not deleted
        self.assertEqual(self.svc.schedule(["AAPL"], cycle_days=0, allow_routine=True)
                         ["enqueued"], 1)
        self.assertEqual(self.svc.run_once()["status"], "ok")
        self.assertEqual(self.svc.read("AAPL")["status"], "fresh")


class TestH5(Base):
    def test_drills_pass_and_record(self):
        out = OPS.run_drills(self.conn, self.clock)
        self.assertEqual(out["status"], "pass", out)
        names = {c["name"] for c in out["checks"]}
        self.assertEqual(names, {
            "db_integrity", "release_pointer", "raw_archive_sample",
            "yahoo_scheduler_only_429", "atomic_publish_failure",
            "concurrent_reads_no_admission"})
        row = self.conn.execute(
            "SELECT status FROM drill_reports").fetchone()
        self.assertEqual(row[0], "pass")


if __name__ == "__main__":
    unittest.main()
