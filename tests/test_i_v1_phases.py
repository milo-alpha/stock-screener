"""Sol plan phases 0-8 (2026-12-22): I v1 shadow, Yahoo bars gate,
SEC cache TTL split, PIT parity, diagnostics, dead-code removal."""
import json
import os
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from screener import data as D
from screener import rules as R
from screener.institutional import (KEY_I, evaluate_i, ledger_for_rows,
                                    mode_from_env, pit_parity,
                                    required_gain)


def ev(h0, h1, resolved=8794, reference=8962, **kw):
    return evaluate_i(h0=h0, h1=h1, cohort_resolved=resolved,
                      cohort_reference=reference, **kw)


class TestIV1(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(required_gain(100), 5)
        self.assertEqual(required_gain(101), 6)
        self.assertEqual(ev(15, 20)["outcome"], "pass")
        self.assertEqual(ev(20, 24)["outcome"], "fail")   # gain 4 < 5
        self.assertEqual(ev(20, 25)["outcome"], "pass")
        self.assertEqual(ev(100, 105)["outcome"], "pass")
        self.assertEqual(ev(101, 106)["outcome"], "fail")  # needs +6
        self.assertEqual(ev(101, 107)["outcome"], "pass")
        self.assertEqual(ev(400, 401)["outcome"], "fail")  # bare +1 no
        self.assertEqual(ev(10, 19)["reason"], "below_min_managers")

    def test_unknown_never_coerced(self):
        self.assertEqual(ev(None, 50)["outcome"], "unknown")
        self.assertEqual(ev(10, None)["outcome"], "unknown")
        self.assertEqual(ev(10, 50, evidence_reason="no_cusip_figi_mapping")
                         ["outcome"], "unknown")
        self.assertEqual(ev(10, 50, evidence_reason=
                            "possible_corporate_action_artifact")
                         ["outcome"], "unknown")
        # cohort below 95% -> unknown, integer gate
        self.assertEqual(ev(10, 50, resolved=94, reference=100)
                         ["outcome"], "unknown")
        self.assertEqual(ev(10, 50, resolved=95, reference=100)
                         ["outcome"], "pass")
        self.assertEqual(ev(10, 50, resolved=None)["outcome"], "unknown")

    def test_not_applicable_vs_unknown_scope(self):
        self.assertEqual(ev(0, 0, in_scope=False)["outcome"],
                         "not_applicable")
        self.assertEqual(ev(0, 0, in_scope=None)["outcome"], "unknown")

    def test_diagnostics_never_gate(self):
        base = ev(20, 30)
        diag = ev(20, 30, ownership_pct=0.95, top1_pct=0.9)
        self.assertEqual(base["outcome"], diag["outcome"])
        self.assertEqual(diag["diagnostics"]
                         ["public_13f_pct_class_shares_outstanding"], 0.95)
        off = ev(20, 30, ownership_pct=0.5, diagnostics_enabled=False)
        self.assertIsNone(off["diagnostics"]
                          ["public_13f_pct_class_shares_outstanding"])
        self.assertEqual(off["outcome"], "pass")
        bad = ev(20, 30, ownership_pct=float("nan"), top1_pct=-1)
        self.assertIsNone(bad["diagnostics"]
                          ["public_13f_pct_class_shares_outstanding"])
        self.assertIsNone(bad["diagnostics"]
                          ["public_13f_top1_pct_reported_shares"])

    def test_mode_env_fail_closed(self):
        self.assertEqual(mode_from_env({}), "enforced")  # Karlos-directed 2026-12-22
        self.assertEqual(mode_from_env({"I_V1_MODE": "enforced"}),
                         "enforced")
        self.assertEqual(mode_from_env({"I_V1_MODE": "bogus"}), "off")

    def test_ledger_reconciles(self):
        rows = [{"outcome": o} for o in
                ("pass", "fail", "unknown", "not_applicable", "pass")]
        led = ledger_for_rows(rows, expected=5)
        self.assertTrue(led["reconciles"])
        self.assertEqual(led["total"], 5)
        self.assertFalse(ledger_for_rows(rows, expected=518)
                         ["reconciles"])

    def test_can_slim_i_shadow_vs_enforced(self):
        kw = dict(c_eps_growth=0.5, c_reason=None, a_result=True,
                  a_reason=None, is_new_high=True, catalyst=None,
                  s_rule=R.rule(R.PASS), rs_rating=90, market_ok=True)
        shadow = R.can_slim(**kw)  # no i_result -> unknown
        self.assertEqual(shadow["rules"]["I"]["status"], "unknown")
        self.assertEqual(shadow["label"], "可評估項全通過；I 待補")
        enforced = R.can_slim(**kw, i_result=ev(20, 30))
        self.assertEqual(enforced["rules"]["I"]["status"], "pass")
        self.assertEqual(enforced["label"], "完整通過")
        self.assertEqual(enforced["group"], "完整通過")
        failed = R.can_slim(**kw, i_result=ev(20, 21))
        self.assertEqual(failed["rules"]["I"]["status"], "fail")
        self.assertEqual(failed["label"], "不符合")
        self.assertEqual(failed["group"], "不符合")
        # relabel after pin replaces I: unknown never coerced
        base = {k: "pass" for k in "CANSLM"}
        self.assertEqual(R.relabel_can_slim({**base, "I": "pass"})["label"],
                         "完整通過")
        self.assertEqual(R.relabel_can_slim({**base, "I": "fail"})["label"],
                         "不符合")
        unk = R.relabel_can_slim({**base, "I": "unknown"})
        self.assertEqual(unk["label"], "可評估項全通過；I 待補")
        self.assertEqual(unk["status"], "unknown")


class TestYahooGate(unittest.TestCase):
    def test_spacing_and_worker_cap(self):
        sleeps, now = [], [1000.0]
        gate = D.YahooBarsGate(spacing=0.25, clock=lambda: now[0],
                               sleep=sleeps.append,
                               state_path=Path(tempfile.mkdtemp()) / "g.json")
        gate.acquire()
        gate.acquire()
        self.assertEqual(sleeps, [0.25])
        with mock.patch.dict(os.environ,
                             {"SCREENER_YAHOO_BARS_WORKERS": "99"}):
            self.assertEqual(gate.max_workers, 99)
        self.assertEqual(D.BARS_GATE.max_workers, 4)  # default cap

    def test_429_cooldown_durable_and_retry_after_floor(self):
        path = Path(tempfile.mkdtemp()) / "g.json"
        gate = D.YahooBarsGate(spacing=0, state_path=path)
        until = gate.record_429("120")  # floor 600s applies
        self.assertGreaterEqual(until - time.time(), 590)
        with self.assertRaises(D.YahooCooldown):
            gate.acquire()
        # restart: new gate instance honours persisted cooldown
        gate2 = D.YahooBarsGate(spacing=0, state_path=path)
        with self.assertRaises(D.YahooCooldown):
            gate2.acquire()

    def test_kill_switch_serves_stale_no_send(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bars" / "AAPL.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"symbol": "AAPL", "close": [1]}))
            with mock.patch.object(D, "DATA", Path(td)), \
                    mock.patch.dict(os.environ,
                                    {"SCREENER_YAHOO_BARS_DISABLED": "1"}), \
                    mock.patch.object(D, "_get") as get:
                out = D.fetch_bars("AAPL", refresh=True)
            get.assert_not_called()
            self.assertEqual(out["close"], [1])

    def test_429_in_produce_records_cooldown(self):
        err = urllib.error.HTTPError("u", 429, "slow", 
                                     {"Retry-After": "900"}, None)
        gate = D.YahooBarsGate(
            spacing=0, state_path=Path(tempfile.mkdtemp()) / "g.json")
        with mock.patch.object(D, "BARS_GATE", gate), \
                mock.patch.object(D, "_get", side_effect=err):
            with self.assertRaises(urllib.error.HTTPError):
                D._produce_bars("AAPL")
        with self.assertRaises(D.YahooCooldown):
            gate.acquire()


class TestSecCacheTtl(unittest.TestCase):
    def test_ttl_classes(self):
        self.assertIsNone(D.SEC_CACHE_TTL["immutable"])
        self.assertEqual(D.SEC_CACHE_TTL["metadata"], 86400)
        self.assertEqual(D.SEC_CACHE_TTL["facts"], 86400)

    def test_stale_metadata_refetches_fresh_does_not(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "x.json"
            path.write_text(json.dumps({"v": 1}))
            old = time.time() - 90000
            os.utime(path, (old, old))
            data, cached = D._cache_json(path, lambda: {"v": 2},
                                         ttl_seconds=86400)
            self.assertEqual((data, cached), ({"v": 2}, False))
            data, cached = D._cache_json(path, lambda: {"v": 3},
                                         ttl_seconds=86400)
            self.assertEqual((data, cached), ({"v": 2}, True))

    def test_immutable_never_expires_and_stale_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "x.json"
            path.write_text(json.dumps({"v": 1}))
            old = time.time() - 10 * 365 * 86400
            os.utime(path, (old, old))
            data, cached = D._cache_json(path, lambda: {"v": 2},
                                         ttl_seconds=None)
            self.assertEqual((data, cached), ({"v": 1}, True))
            # mutable + producer failure -> stale last-good, not blank
            def boom():
                raise RuntimeError("sec down")
            data, cached = D._cache_json(path, boom, ttl_seconds=86400)
            self.assertEqual((data, cached), ({"v": 1}, True))

    def test_contact_env_driven(self):
        with mock.patch.dict(os.environ,
                             {"SCREENER_CONTACT_EMAIL": "a@b.example"}):
            self.assertIn("a@b.example", D.sec_ua())


class TestPitParity(unittest.TestCase):
    FILINGS = [
        {"accession": "a1", "form": "13F-HR", "filer_cik": 1,
         "period_of_report": "2026-09-30", "filed_at": 100,
         "amendment_type": None},
        {"accession": "a2", "form": "13F-HR/A", "filer_cik": 1,
         "period_of_report": "2026-09-30", "filed_at": 200,
         "amendment_type": "restatement"},
        {"accession": "b1", "form": "13F-HR", "filer_cik": 2,
         "period_of_report": "2026-09-30", "filed_at": 100,
         "amendment_type": None},
        {"accession": "b2", "form": "13F-HR/A", "filer_cik": 2,
         "period_of_report": "2026-09-30", "filed_at": 150,
         "amendment_type": "unknown"},
    ]
    HOLDINGS = [
        {"accession": "a1", "manager_cik": 1, "cusip": "X",
         "shares": 10, "share_type": "SH", "put_call": None},
        {"accession": "a2", "manager_cik": 1, "cusip": "Y",
         "shares": 10, "share_type": "SH", "put_call": None},
        {"accession": "b1", "manager_cik": 2, "cusip": "X",
         "shares": 10, "share_type": "SH", "put_call": None},
        {"accession": "a2", "manager_cik": 1, "cusip": "Z",
         "shares": 10, "share_type": "SH", "put_call": "Call"},
    ]

    def test_later_restatement_invisible_at_early_cutoff(self):
        early = pit_parity(self.FILINGS, self.HOLDINGS, cutoff=120)
        self.assertTrue(early["parity"])
        self.assertEqual(early["cusips"], 1)  # X only, a1+b1
        late = pit_parity(self.FILINGS, self.HOLDINGS, cutoff=300)
        self.assertTrue(late["parity"])
        self.assertEqual(late["cusips"], 1)  # Y only; mgr2 quarantined
        self.assertEqual(len(late["quarantined"]), 1)


class TestDeadCodeGone(unittest.TestCase):
    def test_dead_modules_deleted(self):
        root = Path(__file__).resolve().parent.parent / "screener"
        for name in ("fundamentals.py", "edgar_thin.py", "sentiment.py"):
            self.assertFalse((root / name).exists(), name)
        self.assertFalse((root / "core").exists())
        self.assertFalse(hasattr(D, "fetch_constituents"))


if __name__ == "__main__":
    unittest.main()
