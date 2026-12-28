import unittest

import numpy as np
import pandas as pd

from screener.pattern_engine import (aggregate_bars, build_pattern_scan,
                                     evaluate_timeframes, select_best)
from screener.patterns import (evaluate_chart_patterns, risk_reward)
from tests.test_candle_chart import chart_patterns, path_df


def names(df, **kw):
    return chart_patterns(df, **kw)[1]


class TestNewDetectors(unittest.TestCase):
    def test_triple_bottom_suppresses_double(self):
        df = path_df([(0, 120), (10, 110), (22, 90), (34, 105), (46, 91),
                      (58, 106), (70, 90.5), (80, 100)], tail=2)
        got = names(df)
        self.assertIn("TRIPLE_BOTTOM", got)
        self.assertNotIn("DOUBLE_BOTTOM", got)

    def test_triple_top(self):
        df = path_df([(0, 80), (10, 90), (22, 110), (34, 95), (46, 109),
                      (58, 94), (70, 110.5), (80, 100)], tail=2)
        self.assertIn("TRIPLE_TOP", names(df))

    def test_multiple_bottom(self):
        df = path_df([(0, 125), (8, 115), (18, 90), (28, 105), (38, 91),
                      (48, 106), (58, 90.5), (68, 105), (78, 91),
                      (86, 100)], tail=2)
        got = names(df)
        self.assertIn("MULTIPLE_BOTTOM", got)
        self.assertNotIn("TRIPLE_BOTTOM", got)

    def test_multiple_top(self):
        df = path_df([(0, 75), (8, 85), (18, 110), (28, 95), (38, 109),
                      (48, 94), (58, 110.5), (68, 95), (78, 109),
                      (86, 100)], tail=2)
        self.assertIn("MULTIPLE_TOP", names(df))

    def test_inverse_cup_handle(self):
        # rim 100 -> dome 125 -> rim 101 -> handle bounce 107 -> 103
        df = path_df([(0, 110), (10, 100), (35, 125), (60, 101),
                      (68, 107), (74, 103)], tail=2)
        r, got = chart_patterns(df)
        self.assertIn("INVERSE_CUP_HANDLE", got)
        x = [y for y in [r["primary"]] + r["secondary"]
             if y["pattern"] == "INVERSE_CUP_HANDLE"][0]
        self.assertEqual(x["direction"], "bearish")
        self.assertLess(x["target"], x["trigger"])
        self.assertGreater(x["invalidation"], x["trigger"])

    def test_rounding_bottom_and_top(self):
        x = np.linspace(0, 1, 90)
        bottom = 100 - 80 * x * (1 - x)  # rim 100, vertex 80
        df = pd.DataFrame({"open": bottom, "high": bottom + 0.3,
                           "low": bottom - 0.3, "close": bottom,
                           "volume": np.full(90, 1000.0)})
        self.assertIn("ROUNDING_BOTTOM", names(df))
        top = 80 + 80 * x * (1 - x)
        df2 = pd.DataFrame({"open": top, "high": top + 0.3,
                            "low": top - 0.3, "close": top,
                            "volume": np.full(90, 1000.0)})
        self.assertIn("ROUNDING_TOP", names(df2))

    def test_horizontal_and_tl_sr_named(self):
        df = path_df([(0, 102), (10, 110), (20, 95), (30, 110),
                      (40, 95), (50, 110), (60, 96), (68, 102)], tail=2)
        got = names(df)
        self.assertTrue(any(g.startswith("HORIZONTAL_") for g in got), got)
        chan = path_df([(0, 95), (10, 100), (20, 90), (30, 105), (40, 95),
                        (50, 110), (60, 100), (70, 108)], tail=2)
        got2 = names(chan)
        self.assertIn("CHANNEL_UP", got2)
        self.assertTrue(any(g.startswith("TL_") for g in got2), got2)

    def test_channel_down_and_flat(self):
        down = path_df([(0, 110), (10, 115), (20, 100), (30, 108),
                        (40, 93), (50, 101), (60, 86), (70, 94)], tail=2)
        self.assertIn("CHANNEL_DOWN", names(down))

    def test_symmetric_bearish_context(self):
        # steep fall into a symmetric triangle
        df = path_df([(0, 150), (15, 85), (25, 125), (35, 92),
                      (45, 118), (55, 98), (65, 112), (72, 105)], tail=2)
        got = names(df)
        self.assertIn("SYMMETRIC_TRIANGLE_BEARISH", got)

    def test_every_pattern_has_quality_status5_rr(self):
        df = path_df([(0, 102), (10, 110), (20, 95), (30, 110),
                      (40, 95), (50, 110), (60, 96), (68, 102)], tail=2)
        r = evaluate_chart_patterns(df, True)
        for x in [r["primary"]] + r["secondary"]:
            self.assertIn(x["status5"], ("forming", "just_breakout",
                                         "confirmed", "extended", "expired"))
            self.assertTrue(0 <= x["quality_score"] <= 100)
            self.assertIn("not_probability", x["quality_basis"])
            self.assertIn(x["rr"]["status"], ("ok", "unknown"))
            self.assertIsNotNone(x["trigger"])
            self.assertIsNotNone(x["invalidation"])


class TestRiskReward(unittest.TestCase):
    def test_long_and_short(self):
        self.assertEqual(risk_reward("bullish", 100, 90, 120, "forming")["rr"], 2.0)
        self.assertEqual(risk_reward("bearish", 100, 110, 80, "forming")["rr"], 2.0)

    def test_unknown_reasons(self):
        cases = [
            (("bullish", 100, 90, None, "forming"), "missing_target"),
            (("neutral", 100, 90, 120, "forming"), "direction_undetermined"),
            (("bullish", 100, 90, 120, "extended"), "status_extended"),
            (("bullish", 100, 90, 120, "expired"), "status_expired"),
            (("bullish", 100, 100, 120, "forming"), "nonpositive_risk"),
            (("bearish", 100, 90, 80, "forming"), "nonpositive_risk"),
            (("bullish", 100, 90, 95, "forming"), "nonpositive_reward"),
            (("bullish", 100, 99.9, 120, "forming"), "unreasonable_levels"),
            (("bullish", 100, 60, 120, "forming"), "unreasonable_levels"),
        ]
        for args, reason in cases:
            out = risk_reward(*args)
            self.assertIsNone(out["rr"], args)
            self.assertEqual(out["reason"], reason, args)

    def test_select_best(self):
        pats = [
            {"pattern": "A", "status5": "forming", "quality_score": 90,
             "rr": {"rr": 3.0}},
            {"pattern": "B", "status5": "just_breakout", "quality_score": 50,
             "rr": {"rr": 1.0}},
            {"pattern": "C", "status5": "extended", "quality_score": 99,
             "rr": {"rr": None}},
        ]
        best, best_rr = select_best(pats)
        self.assertEqual(best["pattern"], "B")   # status before quality/RR
        self.assertEqual(best_rr["pattern"], "A")


def daily_bars(n_days=400):
    dates = pd.bdate_range("2025-01-01", periods=n_days)
    close = 100 + np.cumsum(np.sin(np.arange(n_days) / 9.0))
    return {"dates": [d.strftime("%Y-%m-%d") for d in dates],
            "open": list(close), "high": list(close + 1),
            "low": list(close - 1), "close": list(close),
            "volume": [1000.0] * n_days}


class TestAggregation(unittest.TestCase):
    def test_weekly_monthly_exclude_incomplete(self):
        bars = daily_bars()
        weekly = aggregate_bars(bars, "weekly")
        monthly = aggregate_bars(bars, "monthly")
        self.assertIsNotNone(weekly["incomplete_period_excluded"])
        self.assertIsNotNone(monthly["incomplete_period_excluded"])
        # last aggregated bar is before the last daily bar
        self.assertLess(weekly["dates"][-1], bars["dates"][-1])
        self.assertLess(monthly["dates"][-1], bars["dates"][-1])
        # OHLCV aggregation sanity on first monthly bucket
        jan = [i for i, d in enumerate(bars["dates"])
               if d.startswith("2025-01")]
        self.assertEqual(monthly["close"][0], bars["close"][jan[-1]])
        self.assertEqual(monthly["high"][0],
                         max(bars["high"][i] for i in jan))
        self.assertEqual(monthly["volume"][0], 1000.0 * len(jan))

    def test_evaluate_timeframes_and_export(self):
        bars = daily_bars()
        ev = evaluate_timeframes(bars, trend_ok=True)
        self.assertEqual(ev["intraday"]["1H"], "unavailable_no_source")
        self.assertEqual(ev["intraday"]["4H"], "unavailable_no_source")
        for tf in ("daily", "weekly", "monthly"):
            self.assertIn(tf, ev["timeframes"])
        export = build_pattern_scan(
            {"AAA": bars},
            [{"symbol": "AAA", "name": "A", "sector": "X",
              "indices": ["SPX"]}], as_of=bars["dates"][-1])
        self.assertEqual(export["universe_count"], 1)
        self.assertIn("counts_pattern_timeframe_status", export)
        self.assertIn("not advice", export["disclaimer"])

    def test_lookahead_pivot_confirmation(self):
        # A double bottom whose second low is on the last bar cannot be
        # confirmed/forming yet: the pivot is unconfirmed (needs +3 bars).
        df = path_df([(0, 120), (10, 110), (22, 90), (34, 105),
                      (46, 91)], tail=0)
        self.assertNotIn("DOUBLE_BOTTOM", names(df))
        df2 = path_df([(0, 120), (10, 110), (22, 90), (34, 105),
                       (46, 91), (56, 100)], tail=8)
        self.assertIn("DOUBLE_BOTTOM", names(df2))


if __name__ == "__main__":
    unittest.main()
