"""Sol A+C: materialized I shadow ledger, deadline-bounded read."""
import re
import unittest

from screener.i_shadow import (materialize_i_shadow,
                               promotion_evidence, read_i_shadow)
from screener.storage import connect

CLOCK = lambda: 1_800_000_000.0  # noqa: E731


def seed(conn, period="2026-09-30", prior="2026-06-30",
         cutoff=1795996800.0):
    """4 securities: pass, fail, no-cusip unknown, artifact unknown.
    holdings_13f stays empty -- aggregate is the only evidence."""
    secs = [("SEC000001", "PASSCO", ["111111111"]),
            ("SEC000002", "FAILCO", ["222222222"]),
            ("SEC000003", "NOMAP", []),
            ("SEC000004", "ARTCO", ["444444444"]),
            ("SEC000005", "RENAMED", ["555555555", "666666666"])]
    for sid, ticker, cusips in secs:
        conn.execute("INSERT INTO securities VALUES (?,?,?,?,?,?)",
                     (None, sid, ticker, None, 0, 0))
        conn.execute("INSERT INTO security_identifiers VALUES "
                     "(?,?,?,?,?)", (sid, "ticker", ticker, 0, None))
        for c in cusips:
            conn.execute("INSERT INTO security_identifiers VALUES "
                         "(?,?,?,?,?)", (sid, "cusip", c, 0, None))
    agg = [  # cusip, mgr, prior_mgr, panel, panel_prior
        ("111111111", 120, 100, 110, 100),   # +10 >= max(5,5) pass
        ("222222222", 120, 118, 110, 108),   # +2 fail
        ("444444444", 4000, 300, 3900, 298),  # artifact unknown
        ("555555555", 100, 90, 95, 85),
        ("666666666", 50, 500, 45, 480)]
    for cusip, mgr, pmgr, panel, ppanel in agg:
        conn.execute(
            "INSERT INTO holdings_13f_cusip_agg VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (period, prior, cutoff, cusip, None, mgr, pmgr, panel,
             ppanel, panel - ppanel, 8881, 8962, 8794, 0, 0,
             1000, 1000, 0))


class TestMaterializedIShadow(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        seed(self.conn)

    def test_materialize_and_read_ledger_no_holdings_scan(self):
        out = materialize_i_shadow(self.conn, CLOCK)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["scannedHoldingsRows"], 0)
        self.assertEqual(out["ledger"],
                         {"pass": 1, "fail": 1, "unknown": 3,
                          "not_applicable": 0, "total": 5,
                          "expected": 5, "reconciles": True})
        reasons = {u["symbol"]: u["reason"] for u in out["unknowns"]}
        self.assertEqual(reasons["NOMAP"], "no_cusip_figi_mapping")
        self.assertEqual(reasons["ARTCO"],
                         "possible_corporate_action_artifact")
        self.assertEqual(reasons["RENAMED"],
                         "historical_cusip_union_not_in_aggregate")
        # read path must never touch holdings_13f (the 7.36M table)
        traced = []
        self.conn.set_trace_callback(traced.append)
        read = read_i_shadow(self.conn, expected=5)
        self.conn.set_trace_callback(None)
        self.assertEqual(read["status"], "ok")
        self.assertEqual(read["ledger"]["total"], 5)
        self.assertTrue(read["ledger"]["reconciles"])
        self.assertEqual(read["scannedHoldingsRows"], 0)
        self.assertFalse(any(re.search(r"\bholdings_13f\b", q)
                             for q in traced), traced)

    def test_idempotent_and_unavailable_before_materialize(self):
        read = read_i_shadow(self.conn, expected=5)
        self.assertEqual(read["status"], "unavailable")
        self.assertEqual(read["reason"], "i_shadow_not_materialized")
        first = materialize_i_shadow(self.conn, CLOCK)
        second = materialize_i_shadow(self.conn, CLOCK)
        self.assertEqual(first["runId"], second["runId"])
        self.assertTrue(second["alreadyMaterialized"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM i_shadow_runs").fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM i_shadow_results").fetchone()[0], 5)

    def test_deadline_bounded_read(self):
        materialize_i_shadow(self.conn, CLOCK)
        read = read_i_shadow(self.conn, deadline_seconds=1e-9,
                             expected=5)
        self.assertEqual(read["status"], "deadline_exceeded")
        self.assertEqual(read["scannedHoldingsRows"], 0)

    def test_promotion_gate_not_faked_by_manual_or_reruns(self):
        materialize_i_shadow(self.conn, CLOCK, kind="manual")
        ev = promotion_evidence(self.conn)
        self.assertEqual(ev["quarterPairs"],
                         [["2026-06-30", "2026-09-30"]])
        self.assertEqual(ev["scheduledCandidates"], 0)
        self.assertFalse(ev["gateMet"])
        self.assertFalse(ev["promoted"])
        # same slice as scheduled candidate, twice: counts once
        materialize_i_shadow(self.conn, CLOCK,
                             kind="scheduled_candidate")
        materialize_i_shadow(self.conn, CLOCK,
                             kind="scheduled_candidate")
        ev = promotion_evidence(self.conn)
        self.assertEqual(ev["scheduledCandidates"], 1)
        self.assertFalse(ev["gateMet"])  # still 1 pair / 1 candidate

    def test_no_aggregate_unavailable(self):
        conn = connect(":memory:")
        out = materialize_i_shadow(conn, CLOCK)
        self.assertEqual(out["status"], "unavailable")
        self.assertEqual(out["reason"], "no_materialized_aggregate")


if __name__ == "__main__":
    unittest.main()
