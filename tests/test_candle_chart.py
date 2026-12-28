import unittest
import numpy as np
import pandas as pd
from screener.candle import evaluate_candles
from screener.patterns import evaluate_chart_patterns


def path_df(points, tail=8, vol=1000.0):
    """Interpolate closes through (idx, price) joints; open=prev close."""
    n = points[-1][0] + tail + 1
    close = np.empty(n)
    for (i0, v0), (i1, v1) in zip(points, points[1:]):
        close[i0:i1 + 1] = np.linspace(v0, v1, i1 - i0 + 1)
    close[points[-1][0]:] = points[-1][1]
    open_ = np.clip(np.concatenate([[close[0]], close[:-1]]),
                    close - 0.3, close + 0.3)
    return pd.DataFrame({
        "open": open_, "close": close,
        "high": close + 0.3, "low": close - 0.3,
        "volume": np.full(n, vol)})


def candle_df(signal_bars, declining=True):
    """60 filler bars (declining 120->101 or rising 80->99) + signal bars
    [(o,h,l,c,vol), ...]."""
    base = np.linspace(120, 101, 60) if declining else np.linspace(80, 99, 60)
    rows = [(c, c + 0.4, c - 0.4, c - 0.2, 1000.0) for c in base]
    rows += signal_bars
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"])


def keys(df):
    return [s["key"] for s in evaluate_candles(df)["signals"]]


def chart_patterns(df, trend_ok=True):
    r = evaluate_chart_patterns(df, trend_ok)
    return r, [x["pattern"] for x in
               ([r["primary"]] if r["primary"] else []) + r["secondary"]]


class TestCandles(unittest.TestCase):
    def test_bullish_engulfing(self):
        df = candle_df([(100, 100.5, 97.5, 98, 1000), (97.5, 101.5, 97, 101, 1600)])
        sig = evaluate_candles(df)["signals"]
        self.assertIn("bullish_engulfing", [s["key"] for s in sig])
        s = [x for x in sig if x["key"] == "bullish_engulfing"][0]
        self.assertEqual(s["direction"], "bullish"); self.assertEqual(s["bars_ago"], 0)
        self.assertTrue(s["volume_confirm"]); self.assertGreaterEqual(s["strength"], 2)

    def test_bearish_engulfing(self):
        df = candle_df([(100, 102.5, 99.5, 102, 1000), (102.5, 103, 98.5, 99, 1600)],
                       declining=False)
        self.assertIn("bearish_engulfing", keys(df))

    def test_hammer_and_shooting_star(self):
        hammer = candle_df([(100, 100.6, 96, 100.5, 1500)])
        self.assertIn("hammer", keys(hammer))
        star = candle_df([(100, 105, 99.8, 101, 1500)], declining=False)
        self.assertIn("shooting_star", keys(star))
        # same hammer shape in uptrend is not labelled hammer
        self.assertNotIn("hammer", keys(candle_df([(100, 100.6, 96, 100.5, 1500)],
                                                  declining=False)))

    def test_doji_neutral(self):
        df = candle_df([(100, 102, 98, 100.1, 1000)])
        sig = [s for s in evaluate_candles(df)["signals"] if s["key"] == "doji"]
        self.assertTrue(sig); self.assertEqual(sig[0]["direction"], "neutral")

    def test_morning_and_evening_star(self):
        morning = candle_df([(105, 105.5, 99.5, 100, 1000),
                             (99, 99.8, 98.2, 99.2, 700),
                             (100, 103.5, 99.8, 103, 1600)])
        self.assertIn("morning_star", keys(morning))
        evening = candle_df([(95, 100.5, 94.5, 100, 1000),
                             (101, 101.8, 100.2, 100.8, 700),
                             (100, 100.2, 96.5, 97, 1600)], declining=False)
        self.assertIn("evening_star", keys(evening))

    def test_piercing_and_dark_cloud(self):
        piercing = candle_df([(105, 105.5, 99.5, 100, 1000),
                              (99, 103.5, 98.8, 103, 1500)])
        self.assertIn("piercing", keys(piercing))
        dark = candle_df([(95, 100.5, 94.5, 100, 1000),
                          (101, 101.2, 96.5, 97, 1500)], declining=False)
        self.assertIn("dark_cloud", keys(dark))

    def test_harami_both(self):
        bull = candle_df([(105, 105.5, 99.5, 100, 1000),
                          (101, 102.5, 100.5, 102, 800)])
        self.assertIn("bullish_harami", keys(bull))
        bear = candle_df([(95, 100.5, 94.5, 100, 1000),
                          (99, 99.5, 97.5, 98, 800)], declining=False)
        self.assertIn("bearish_harami", keys(bear))

    def test_no_signal_vs_insufficient(self):
        plain = candle_df([(100, 101, 99, 100.8, 1000)])
        r = evaluate_candles(plain)
        self.assertEqual(r["status"], "ok")
        short = evaluate_candles(plain.head(20))
        self.assertEqual(short["status"], "insufficient_data")
        self.assertEqual(short["signals"], [])


class TestChartPatterns(unittest.TestCase):
    def test_double_bottom_and_top(self):
        df = path_df([(0, 110), (10, 110), (22, 90), (34, 105), (46, 91), (58, 100)])
        r, pats = chart_patterns(df)
        self.assertIn("DOUBLE_BOTTOM", pats)
        prim = [x for x in [r["primary"]] + r["secondary"]
                if x["pattern"] == "DOUBLE_BOTTOM"][0]
        self.assertEqual(prim["status"], "candidate")
        self.assertAlmostEqual(prim["neckline"], 105, delta=0.5)
        self.assertGreater(prim["target"], 105)
        df2 = path_df([(0, 90), (10, 90), (22, 110), (34, 95), (46, 109), (58, 100)])
        self.assertIn("DOUBLE_TOP", chart_patterns(df2)[1])
        # unequal lows -> no double bottom
        df3 = path_df([(0, 110), (15, 90), (30, 105), (45, 80), (60, 95)])
        self.assertNotIn("DOUBLE_BOTTOM", chart_patterns(df3)[1])

    def test_head_shoulders_both(self):
        df = path_df([(0, 95), (12, 110), (24, 100), (36, 120),
                      (48, 101), (60, 111), (72, 103)])
        self.assertIn("HEAD_SHOULDERS", chart_patterns(df)[1])
        df2 = path_df([(0, 105), (12, 90), (24, 100), (36, 80),
                       (48, 99), (60, 89), (72, 97)])
        self.assertIn("INVERSE_HEAD_SHOULDERS", chart_patterns(df2)[1])
        # head not higher than shoulders -> none
        df3 = path_df([(0, 95), (12, 110), (24, 100), (36, 111),
                       (48, 101), (60, 110), (72, 103)])
        self.assertNotIn("HEAD_SHOULDERS", chart_patterns(df3)[1])

    def test_triangles(self):
        asc = path_df([(0, 100), (10, 110), (20, 90), (30, 110),
                       (40, 97), (50, 110), (60, 103), (66, 107)], tail=2)
        self.assertIn("ASCENDING_TRIANGLE", chart_patterns(asc)[1])
        desc = path_df([(0, 100), (10, 90), (20, 110), (30, 90),
                        (40, 103), (50, 90), (60, 97), (66, 93)], tail=2)
        self.assertIn("DESCENDING_TRIANGLE", chart_patterns(desc)[1])
        sym = path_df([(0, 100), (10, 115), (20, 85), (30, 110),
                       (40, 90), (50, 106), (60, 94), (68, 100)])
        # prior +15% run into the triangle -> bullish-context variant
        self.assertIn("SYMMETRIC_TRIANGLE_BULLISH", chart_patterns(sym)[1])

    def test_flags(self):
        bull = path_df([(0, 90), (30, 90), (40, 110), (48, 104),
                        (54, 107), (60, 105), (66, 106)])
        self.assertIn("BULL_FLAG", chart_patterns(bull)[1])
        bear = path_df([(0, 110), (30, 110), (40, 90), (48, 96),
                        (54, 93), (60, 95), (66, 94)])
        self.assertIn("BEAR_FLAG", chart_patterns(bear)[1])
        # weak pole (<8%) -> no flag
        weak = path_df([(0, 100), (30, 100), (40, 105), (48, 102),
                        (54, 104), (60, 103), (66, 103.5)])
        self.assertNotIn("BULL_FLAG", chart_patterns(weak)[1])

    def test_channel_and_rectangle(self):
        chan = path_df([(0, 95), (10, 100), (20, 90), (30, 105), (40, 95),
                        (50, 110), (60, 100), (70, 108)])
        # rising parallel rails -> CHANNEL_UP split (alias CHANNEL)
        self.assertIn("CHANNEL_UP", chart_patterns(chan)[1])
        rect = path_df([(0, 102), (10, 110), (20, 95), (30, 110),
                        (40, 95), (50, 110), (60, 96), (68, 102)])
        self.assertIn("RECTANGLE", chart_patterns(rect)[1])

    def test_trend_gate_and_no_setup(self):
        df = path_df([(0, 110), (10, 110), (22, 90), (34, 105), (46, 91), (58, 100)])
        r, _ = chart_patterns(df, trend_ok=False)
        prim = [x for x in [r["primary"]] + r["secondary"]
                if x["pattern"] == "DOUBLE_BOTTOM"][0]
        self.assertEqual(prim["status"], "similar_not_uptrend")
        self.assertEqual(prim["raw_status"], "candidate")
        up = path_df([(0, 80), (70, 120)])
        r2, _ = chart_patterns(up)
        self.assertIn(r2["status"], ("no_setup", "candidate", "confirmed",
                                     "similar_not_uptrend", "invalidated"))
        short = evaluate_chart_patterns(up.head(20), True)
        self.assertEqual(short["status"], "insufficient_data")


if __name__ == "__main__":
    unittest.main()
