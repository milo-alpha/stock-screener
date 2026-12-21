import unittest
import numpy as np
import pandas as pd
from screener.candle import evaluate_candles
from screener.patterns import evaluate_chart_patterns
from tests.test_candle_chart import candle_df, path_df, chart_patterns


def sig(df, key, **kw):
    return [s for s in evaluate_candles(df, **kw)["signals"]
            if s["key"] == key]


class TestCandleV2(unittest.TestCase):
    def test_marubozu_requires_volume(self):
        hi = candle_df([(100, 110.5, 99.8, 110, 1600)], declining=False)
        self.assertTrue(sig(hi, "bullish_marubozu"))
        lo = candle_df([(100, 110.5, 99.8, 110, 800)], declining=False)
        self.assertFalse(sig(lo, "bullish_marubozu"))
        bear = candle_df([(110, 110.2, 99.5, 100, 1600)])
        self.assertTrue(sig(bear, "bearish_marubozu"))

    def test_inverted_hammer_and_hanging_man(self):
        inv = candle_df([(100, 105, 99.9, 101, 900)])  # declining filler
        s = sig(inv, "inverted_hammer")
        self.assertTrue(s); self.assertTrue(s[0]["needs_confirm"])
        self.assertEqual(s[0]["short_trend"], "down")
        hang = candle_df([(100, 100.6, 96, 100.5, 900)], declining=False)
        self.assertTrue(sig(hang, "hanging_man"))
        self.assertFalse(sig(hang, "hammer"))

    def test_three_soldiers_crows(self):
        sol = candle_df([(100, 103.2, 99.8, 103, 1000),
                         (102, 105.2, 101.8, 105, 1000),
                         (104, 107.2, 103.8, 107, 1000)], declining=False)
        self.assertTrue(sig(sol, "three_white_soldiers"))
        crow = candle_df([(107, 107.2, 103.8, 104, 1000),
                          (105, 105.2, 101.8, 102, 1000),
                          (103, 103.2, 99.8, 100, 1000)])
        self.assertTrue(sig(crow, "three_black_crows"))

    def test_volume_not_required_hesitation(self):
        doji = candle_df([(100, 102, 98, 100.1, 300)])
        self.assertTrue(sig(doji, "doji"))
        harami = candle_df([(105, 105.5, 99.5, 100, 1000),
                            (101, 102.5, 100.5, 102, 300)])
        self.assertTrue(sig(harami, "bullish_harami"))
        # engulfing without volume is suppressed
        eng = candle_df([(100, 100.5, 97.5, 98, 1000),
                         (97.5, 101.5, 97, 101, 800)])
        self.assertFalse(sig(eng, "bullish_engulfing"))

    def test_unified_fields_and_strength_ladder(self):
        df = candle_df([(100, 100.5, 97.5, 98, 1000),
                        (97.5, 101.5, 97, 101, 1600)])
        s = sig(df, "bullish_engulfing")[0]
        for k in ("pattern", "bias", "short_trend", "macro_trend",
                  "needs_confirm"):
            self.assertIn(k, s)
        self.assertEqual(s["bias"], "bullish")
        self.assertGreaterEqual(s["strength"], 2)  # context: short down
        s3 = sig(df, "bullish_engulfing", key_levels=[101.0])[0]
        self.assertEqual(s3["strength"], 3)
        self.assertTrue(s3["near_key_level"])
        far = sig(df, "bullish_engulfing", key_levels=[200.0])[0]
        self.assertLess(far["strength"], 3)

    def test_macro_not_hard_gate(self):
        # Strong macro uptrend (rising filler) with short pullback hammer:
        # last 6 bars decline so short_trend=down while close>SMA50.
        base = np.linspace(80, 120, 60)
        rows = [(c, c + 0.4, c - 0.4, c - 0.2, 1000.0) for c in base]
        for c in np.linspace(119, 114, 6):
            rows.append((c + 0.5, c + 0.7, c - 0.2, c, 1000.0))
        rows.append((114, 114.6, 110, 114.5, 900.0))
        df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"])
        s = sig(df, "hammer")
        self.assertTrue(s)
        self.assertEqual(s[0]["macro_trend"], "up")
        self.assertEqual(s[0]["short_trend"], "down")


class TestNewChartPatterns(unittest.TestCase):
    def test_high_tight_flag(self):
        # 50 -> 100 in 30 bars, 10-bar pullback to ~85, vol shrinks
        pts = [(0, 50), (30, 50), (60, 100), (65, 86), (70, 92), (74, 90)]
        df = path_df(pts, tail=0)
        df["volume"] = np.where(np.arange(len(df)) <= 60, 2000.0, 800.0)
        r, pats = chart_patterns(df)
        self.assertIn("HIGH_TIGHT_FLAG", pats)

    def test_wedges(self):
        rising = path_df([(0, 80), (12, 100), (24, 88), (36, 106),
                          (48, 98), (60, 110), (68, 104)], tail=2)
        self.assertIn("RISING_WEDGE", chart_patterns(rising)[1])
        falling = path_df([(0, 120), (12, 100), (24, 112), (36, 94),
                           (48, 102), (60, 90), (68, 96)], tail=2)
        self.assertIn("FALLING_WEDGE", chart_patterns(falling)[1])

    def test_broadening(self):
        df = path_df([(0, 100), (12, 110), (24, 92), (36, 114),
                      (48, 88), (60, 118), (68, 108)], tail=2)
        self.assertIn("BROADENING_TOP", chart_patterns(df)[1])

    def test_pipe_bottom_top(self):
        rows = [(100, 100.4, 99.6, 100, 1000.0)] * 60
        rows += [(100, 100.5, 94, 100.2, 1200.0),
                 (100.2, 100.6, 94.2, 100.4, 1200.0)]
        df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"])
        self.assertIn("PIPE_BOTTOM", chart_patterns(df)[1])
        rows2 = [(100, 100.4, 99.6, 100, 1000.0)] * 60
        rows2 += [(100, 106, 99.5, 99.8, 1200.0),
                  (99.8, 105.8, 99.4, 99.6, 1200.0)]
        df2 = pd.DataFrame(rows2, columns=["open", "high", "low", "close", "volume"])
        self.assertIn("PIPE_TOP", chart_patterns(df2)[1])

    def test_island_reversal(self):
        rows = [(100, 100.4, 99.6, 100, 1000.0)] * 60
        rows += [(105, 106, 104.5, 105.5, 1500.0),   # gap up
                 (106, 107, 105.5, 106.5, 1200.0),
                 (99, 99.5, 98, 98.5, 1800.0)]        # gap down
        df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"])
        self.assertIn("ISLAND_REVERSAL_TOP", chart_patterns(df)[1])


if __name__ == "__main__":
    unittest.main()


class TestExtendedAndTargetFloor(unittest.TestCase):
    def _mk(self, direction, trigger, inv, target, close):
        from screener.patterns import _mk
        return _mk("BEAR_FLAG" if direction == "bearish" else "BULL_FLAG",
                   direction, trigger, inv, target, 0, 0, close)

    def test_extended_over_5pct(self):
        x = self._mk("bearish", 100, 110, 80, 93)  # -7% past trigger
        self.assertEqual(x["status"], "confirmed")
        self.assertTrue(x["extended"]); self.assertEqual(x["status_label"], "已延伸")
        y = self._mk("bearish", 100, 110, 80, 97)  # -3%
        self.assertFalse(y["extended"]); self.assertEqual(y["status_label"], "已確認")
        z = self._mk("bullish", 100, 90, 120, 106)
        self.assertTrue(z["extended"])
        # candidate never extended
        c = self._mk("bullish", 100, 90, 120, 94)
        self.assertEqual(c["status"], "candidate"); self.assertFalse(c["extended"])

    def test_target_floor(self):
        self.assertIsNone(self._mk("bearish", 100, 110, -5.33, 95)["target"])
        self.assertIsNone(self._mk("bearish", 100, 110, 0, 95)["target"])
        self.assertIsNone(self._mk("bullish", 100, 90, 95, 101)["target"])  # wrong side
        self.assertIsNone(self._mk("bullish", 100, 90, 250, 101)["target"])  # >100%
        self.assertEqual(self._mk("bearish", 100, 110, 80, 95)["target"], 80)
