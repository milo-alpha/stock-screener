"""Regression tests for the second peer ENGINE criticals.

1 limited-scan publish guard (universe denominator),
2 mixed trading dates / session alignment stale-unknown labelling,
4 paper monotonicity under partial scans,
5 CAN SLIM parity (engine-emitted final I/status/label/group +
  golden vectors),
6 breakout invalidation monotonicity (chart _mk + VCP pre-trigger).
"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import pandas as pd

from screener import rules as R
from screener import scan as SCAN
from screener.events import upsert_events
from screener.patterns import breakout_state
from screener.patterns.contract import _mk
from screener.storage.releases import (ReleaseValidationError,
                                       validate_payload)

FIXTURE = Path(__file__).parent / "fixtures" / "can_slim_golden.json"


def _bars(dates, closes, vols=None):
    n = len(closes)
    return {"dates": dates, "open": closes, "high": closes,
            "low": closes, "close": closes,
            "volume": vols or [1000] * n}


class LimitedScanPublishGuardTest(unittest.TestCase):
    def test_rs_publish_guard_uses_universe_denominator(self):
        # 150 eligible of a 518 universe: coverage_T passes, but a
        # limited pool must not publish universe RS ratings.
        universe = [f"S{i}" for i in range(150)]
        closes = {s: [100.0 + i * 0.01] * 253
                  for i, s in enumerate(universe)}
        liq = {s: 50_000_000 for s in universe}
        out = R.muse_rs(universe, closes, liq, universe_size=518)
        self.assertEqual(out["status"], "insufficient_coverage")
        self.assertEqual(out["ratings"], {})
        self.assertEqual(out["counts"]["universeSize"], 518)
        self.assertEqual(out["counts"]["scannedSize"], 150)
        # Same pool as a full scan publishes.
        full = R.muse_rs(universe, closes, liq)
        self.assertEqual(full["status"], "ok")

    def test_release_validate_refuses_partial(self):
        rows = [{"symbol": f"S{i}", "close": 10.0}
                for i in range(510)]
        payload = {"asOf": "2026-12-29", "results": rows,
                   "scanScope": {"scannedCount": 510,
                                 "universeCount": 518,
                                 "isPartial": True},
                   "universeDetail": {"unionCount": 518,
                                      "scannedCount": 510,
                                      "isPartial": True}}
        # Even though 510/518 coverage would pass the 98% gate and
        # the caller passes the tautological expected_count.
        with self.assertRaises(ReleaseValidationError):
            validate_payload(payload, expected_count=510)

    def test_release_validate_declared_denominator_wins(self):
        rows = [{"symbol": f"S{i}", "close": 10.0}
                for i in range(100)]
        payload = {"asOf": "2026-12-29", "results": rows,
                   "universeDetail": {"unionCount": 518}}
        with self.assertRaises(ReleaseValidationError):
            validate_payload(payload, expected_count=100)


class SessionAlignmentTest(unittest.TestCase):
    def test_alignment_statuses_and_tie(self):
        bars = {
            "A": _bars(["2026-12-28", "2026-12-29"], [1, 2]),
            "B": _bars(["2026-12-28", "2026-12-29"], [1, 2]),
            "C": _bars(["2026-12-24", "2026-12-28"], [1, 2]),
            "D": _bars(["2026-12-29", "2026-12-30"], [1, 2]),
            "E": {"dates": [], "close": []},
        }
        as_of, align = SCAN.session_alignment(
            bars, ["A", "B", "C", "D", "E"])
        self.assertEqual(as_of, "2026-12-29")
        self.assertEqual(align["A"]["status"], "aligned")
        self.assertEqual(align["C"]["status"], "stale")
        self.assertEqual(align["C"]["lagCalendarDays"], 1)
        self.assertEqual(align["D"]["status"], "future")
        self.assertEqual(align["E"]["status"], "missing")

    def test_run_scan_stale_row_unknown_and_labelled(self):
        dates_new = [f"2026-12-{d:02d}" for d in range(1, 30)]
        dates_old = dates_new[:-1]  # one session behind
        closes = [100.0] * 29
        snap = {"constituents": [
            {"symbol": s, "name": s, "sector": "Tech",
             "indices": ["SPX"]} for s in ("NEW1", "NEW2", "OLD")],
            "count": 3,
            "sources": {"SPX": {"snapshotDate": "2026-12-29",
                                 "retrievedAt": "2026-12-29"}}}
        bars_map = {"NEW1": _bars(dates_new, closes),
                    "NEW2": _bars(dates_new, closes),
                    "OLD": _bars(dates_old, closes[:-1]),
                    "^GSPC": _bars(dates_old, closes[:-1])}
        with mock.patch.object(SCAN.D, "fetch_universe",
                               return_value=snap), \
             mock.patch.object(SCAN.D, "fetch_all_bars",
                               return_value=dict(bars_map)), \
             mock.patch.object(SCAN.D, "fetch_ticker_cik",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_eps",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_8k",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_bars",
                               return_value=_bars(dates_new, closes)), \
             mock.patch.object(SCAN.SENT_FETCH,
                               "fetch_sentiment_inputs",
                               return_value={"cnn": None,
                                             "fred": None,
                                             "bundle": None}), \
             mock.patch.object(SCAN.EV, "upsert_events",
                               return_value={}):
            report = SCAN.run_scan(offline=True, limit=2)
        rows = {r["symbol"]: r for r in report["results"]}
        # limit=2 of 3: partial, labelled, denominator is universe.
        self.assertTrue(report["scanScope"]["isPartial"])
        self.assertEqual(report["scanScope"]["universeCount"], 3)
        self.assertEqual(report["counts"]["universeSize"], 3)
        self.assertEqual(set(rows), {"NEW1", "NEW2"})
        # Full scan: stale row unknown-labelled, benchmark stale
        # makes M unknown instead of a stale pass/fail.
        with mock.patch.object(SCAN.D, "fetch_universe",
                               return_value=snap), \
             mock.patch.object(SCAN.D, "fetch_all_bars",
                               return_value=dict(bars_map)), \
             mock.patch.object(SCAN.D, "fetch_ticker_cik",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_eps",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_8k",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_bars",
                               return_value=_bars(dates_new, closes)), \
             mock.patch.object(SCAN.SENT_FETCH,
                               "fetch_sentiment_inputs",
                               return_value={"cnn": None,
                                             "fred": None,
                                             "bundle": None}), \
             mock.patch.object(SCAN.EV, "upsert_events",
                               return_value={}):
            report = SCAN.run_scan(offline=True)
        rows = {r["symbol"]: r for r in report["results"]}
        old = rows["OLD"]
        self.assertEqual(old["dataStatus"], "stale")
        self.assertEqual(old["sessionAlignment"]["status"], "stale")
        self.assertEqual(old["minervini"]["status"], "unknown")
        for k in ("N", "S", "L", "M"):
            self.assertEqual(old["can_slim"]["rules"][k], "unknown",
                             k)
        self.assertIn("stale_session",
                      old["can_slim"]["rule_reasons"]["S"])
        self.assertEqual(old["pat"]["state"], "unknown")
        self.assertIsNone(old["rs"])
        self.assertEqual(report["sessionAlignment"]["stale"], 1)
        self.assertEqual(report["sessionAlignment"]["staleSymbols"],
                         ["OLD"])
        self.assertEqual(report["marketProxy"]["status"], "stale")
        self.assertIsNone(
            report["marketProxy"]["closeAboveSma50AboveSma200"])
        # Movers/rankings exclude the stale session.
        mover_syms = {x["symbol"] for x in
                      report["movers"]["topGainers"]}
        self.assertNotIn("OLD", mover_syms)


class PaperMonotonicTest(unittest.TestCase):
    def _event_result(self, state="confirmed"):
        return [{"symbol": "AAA", "pat": {
            "pattern": "VCP", "state": state, "pivot": 95.0,
            "invalidation": 90.0, "triggered_at": "2026-12-01",
            "confirmed_at": "2026-12-01", "confirm_vol_ratio": 1.6}}]

    def test_partial_scan_never_wipes_matured_paper(self):
        dates = [f"2026-12-{d:02d}" for d in range(1, 23)]
        closes = [100.0] + [110.0] * 21
        with TemporaryDirectory() as td:
            path = Path(td) / "events.json"
            upsert_events(self._event_result(),
                          {"AAA": _bars(dates, closes)},
                          "2026-12-22", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertEqual(ev["paper"]["return_20d"], 10.0)
            self.assertFalse(ev["paper"]["invalidatedWithin20d"])
            # Partial scan: AAA absent, no bars for it.
            upsert_events([], {}, "2026-12-23", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertEqual(ev["paper"]["return_20d"], 10.0)
            self.assertEqual(ev["paper"]["entryClose"], 100.0)
            self.assertFalse(ev["paper"]["invalidatedWithin20d"])
            self.assertEqual(ev["lastSeenAsOf"], "2026-12-22")
            # Shorter bars (entry date missing) also cannot wipe.
            upsert_events(self._event_result(),
                          {"AAA": _bars(dates[-3:], closes[-3:])},
                          "2026-12-24", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertEqual(ev["paper"]["return_20d"], 10.0)

    def test_invalidated_within_20d_unknown_until_window_full(self):
        dates = [f"2026-12-{d:02d}" for d in range(1, 10)]
        closes = [100.0] + [101.0] * 8
        with TemporaryDirectory() as td:
            path = Path(td) / "events.json"
            upsert_events(self._event_result(),
                          {"AAA": _bars(dates, closes)},
                          "2026-12-09", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertIsNone(ev["paper"]["invalidatedWithin20d"])
            self.assertIsNone(ev["paper"]["return_20d"])

    def test_state_never_regresses_and_terminal_updates(self):
        dates = [f"2026-12-{d:02d}" for d in range(1, 10)]
        bars = {"AAA": _bars(dates, [100.0] * 9)}
        with TemporaryDirectory() as td:
            path = Path(td) / "events.json"
            upsert_events(self._event_result("confirmed"), bars,
                          "2026-12-09", path=path)
            upsert_events(self._event_result("candidate"), bars,
                          "2026-12-10", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertEqual(ev["state"], "confirmed")
            upsert_events(self._event_result("invalidated"), bars,
                          "2026-12-11", path=path)
            ev = json.loads(path.read_text())["events"][0]
            self.assertEqual(ev["state"], "invalidated")


class CanSlimParityTest(unittest.TestCase):
    def test_golden_vectors(self):
        data = json.loads(FIXTURE.read_text())
        for case in data["cases"]:
            self.assertEqual(
                R.relabel_can_slim(case["rules"]),
                case["expected"], case["name"])
        rows = []
        for name in ("all_pass", "i_fail", "i_unknown",
                     "i_not_applicable"):
            case = next(c for c in data["cases"]
                        if c["name"] == name)
            rows.append({"can_slim": {
                "rules": case["rules"], "iFinal": True,
                **case["expected"]}})
        self.assertEqual(R.can_slim_counts(rows),
                         data["counts_case"]["expected"])

    def test_apply_i_outcome_moves_everything_together(self):
        row = {"rules": {k: "pass" for k in "CANSLM"},
               "rule_reasons": {}, "status": "unknown",
               "label": "待補證據", "group": "待補證據",
               "iFinal": False}
        R.apply_i_outcome(row, "not_applicable", "out_of_scope")
        self.assertEqual(row["rules"]["I"], "not_applicable")
        self.assertEqual(
            (row["status"], row["label"], row["group"]),
            ("pass", "完整通過", "完整通過"))
        self.assertTrue(row["iFinal"])
        R.apply_i_outcome(row, "fail", "broadening_below_threshold")
        self.assertEqual(
            (row["status"], row["label"], row["group"]),
            ("fail", "不符合", "不符合"))
        self.assertEqual(row["rule_reasons"]["I"],
                         "broadening_below_threshold")

    def test_finalize_report_recomputes_aggregates(self):
        rows = []
        for i_outcome in ("pass", "fail", "unknown"):
            cs = {"rules": {**{k: "pass" for k in "CANSLM"},
                            "I": "unknown"},
                  "rule_reasons": {}, "iFinal": False}
            cs.update(R.relabel_can_slim(cs["rules"]))
            R.apply_i_outcome(cs, i_outcome, None)
            rows.append({"symbol": i_outcome, "can_slim": cs,
                         "dataStatus": "aligned",
                         "minervini": {"status": "fail"}})
        report = {"results": rows, "counts": {},
                  "unknownCounts": {"I": 3},
                  "quickScreener": {}, "dashboard": {}}
        SCAN.finalize_can_slim_report(report)
        self.assertEqual(report["unknownCounts"]["I"], 1)
        self.assertEqual(report["counts"]["canSlimCompletePass"], 1)
        self.assertTrue(report["canSlimFinal"])
        self.assertEqual(
            report["quickScreener"]["canSlimCompletePass"], 1)
        self.assertEqual(
            report["dashboard"]["quickScreener"]
            ["canSlimFinalEvaluable"], 2)


class BreakoutMonotonicTest(unittest.TestCase):
    def _df(self, closes, vols=None):
        n = len(closes)
        return pd.DataFrame({
            "open": closes, "high": closes, "low": closes,
            "close": closes, "volume": vols or [1000] * n})

    def test_vcp_pre_trigger_invalidation_kills_setup(self):
        # Invalidation first, then recovery through pivot with
        # volume: previously candidate/extended, now invalidated.
        closes = [100.0] * 60 + [90.0, 112.0, 113.0]
        vols = [1000] * 60 + [1000, 5000, 5000]
        setup = {"pivot": 105.0, "invalidation": 95.0,
                 "pivot_confirm_idx": 59}
        out = breakout_state(self._df(closes, vols), setup)
        self.assertEqual(out["state"], "invalidated")
        self.assertIsNone(out["triggered_idx"])

    def test_mk_confirmed_then_invalidated_then_recovered(self):
        closes = [100.0] * 10 + [110.0, 90.0, 112.0]
        out = _mk("DOUBLE_BOTTOM", "bullish", 105.0, 95.0, 125.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["status"], "invalidated")
        self.assertEqual(out["status5"], "expired")

    def test_mk_candidate_invalidated_then_recovered(self):
        closes = [100.0] * 10 + [90.0, 100.0]
        out = _mk("DOUBLE_BOTTOM", "bullish", 105.0, 95.0, 125.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["status"], "invalidated")

    def test_mk_confirmed_pullback_not_demoted(self):
        closes = [100.0] * 10 + [110.0, 100.0]
        out = _mk("DOUBLE_BOTTOM", "bullish", 105.0, 95.0, 125.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["status"], "confirmed")
        self.assertFalse(out["extended"])

    def test_mk_bearish_mirror(self):
        closes = [100.0] * 10 + [90.0, 110.0, 88.0]
        out = _mk("DOUBLE_TOP", "bearish", 95.0, 105.0, 75.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["status"], "invalidated")

    def test_mk_neutral_first_side_wins(self):
        # Up first, then through the lower boundary: invalidated
        # bullish, not a fresh bearish confirmation.
        closes = [100.0] * 10 + [110.0, 90.0, 88.0]
        out = _mk("RECTANGLE", "neutral", 105.0, 95.0, 115.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["direction"], "bullish")
        self.assertEqual(out["status"], "invalidated")
        # Down first only: bearish confirmed, levels flipped.
        closes = [100.0] * 10 + [90.0, 88.0]
        out = _mk("RECTANGLE", "neutral", 105.0, 95.0, 115.0,
                  9, len(closes) - 1, closes[-1], closes=closes)
        self.assertEqual(out["direction"], "bearish")
        self.assertEqual(out["status"], "confirmed")
        self.assertEqual(out["trigger"], 95.0)
        self.assertEqual(out["invalidation"], 105.0)

    def test_mk_level_invalidation_monotonic(self):
        closes = [100.0] * 10 + [90.0, 101.0]
        out = _mk("HORIZONTAL_SUPPORT", "bullish", 102.0, 95.0,
                  110.0, 9, len(closes) - 1, closes[-1],
                  {"level_pattern": True}, closes=closes)
        self.assertEqual(out["status"], "invalidated")


if __name__ == "__main__":
    unittest.main()
