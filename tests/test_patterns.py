import unittest
import pandas as pd
from screener.patterns import (atr_wilder, confirmed_pivots, vcp_candidate,
                               breakout_state, chart_levels, evaluate_pattern)


def synthetic_vcp(breakout_close=102, breakout_vol=3000):
    anchors = [90, 100, 85, 100, 90, 100, 95, 99]
    closes = []
    for a, b in zip(anchors, anchors[1:]):
        closes += [a + (b - a) * i / 10 for i in range(10)]
    closes += [99, breakout_close]
    n = len(closes)
    vol = [1000] * n
    for i in range(n - 12, n - 1):
        vol[i] = 500
    vol[-1] = breakout_vol
    return pd.DataFrame({"open": closes, "high": [c + 0.1 for c in closes],
                         "low": [c - 0.1 for c in closes], "close": closes,
                         "volume": vol})


def vcp_frame_and_pivots(legs, n=90):
    """legs: [(idx,'H'|'L',price)] -> df with volume dry-up + pivot tuples."""
    closes = [100.0] * n
    vol = [1000] * n
    for i in range(n - 11, n - 1):
        vol[i] = 500
    df = pd.DataFrame({"open": closes, "high": [c + 0.1 for c in closes],
                       "low": [c - 0.1 for c in closes], "close": closes,
                       "volume": vol})
    pivots = [(idx, kind, price, idx + 3) for idx, kind, price in legs]
    return df, pivots


class TestPatterns(unittest.TestCase):
    def test_vcp_micro_first_depth_rejected(self):
        # PTC-like 1.03% -> 0.53%: below 3% min_first_depth (Neon A).
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 98.97),
             (60, "H", 100.0), (70, "L", 99.47)])
        self.assertIsNone(vcp_candidate(df, piv))

    def test_vcp_valid_12_to_6_accepted(self):
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 88.0),
             (60, "H", 100.0), (70, "L", 94.0)])
        cand = vcp_candidate(df, piv)
        self.assertIsNotNone(cand)
        self.assertEqual(cand["contractions"], [0.12, 0.06])

    def test_vcp_steep_highs_rejected(self):
        # Highs 100 -> 78: retention 0.78 < 0.85 despite shrinking depths.
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 88.0),
             (60, "H", 78.0), (70, "L", 73.32)])
        self.assertIsNone(vcp_candidate(df, piv))

    def test_vcp_stale_last_low_rejected(self):
        # Valid depths/highs but last low 39 bars old (>25).
        df, piv = vcp_frame_and_pivots(
            [(20, "H", 100.0), (30, "L", 88.0),
             (40, "H", 100.0), (50, "L", 94.0)])
        self.assertIsNone(vcp_candidate(df, piv))

    # Exact-boundary gates (Neon): each pair isolates one gate; all other
    # gates (shrinking <=0.8x, last depth <=10%, retention, age, vol
    # dry-up) pass in both members of the pair.
    def test_vcp_last_low_age_boundary_25_pass_26_fail(self):
        # n=90, last bar idx 89: last low at 64 -> age 25 (pass);
        # at 63 -> age 26 (fail). Depths 12% -> 6%, highs 100 -> 100.
        df, piv = vcp_frame_and_pivots(
            [(34, "H", 100.0), (44, "L", 88.0),
             (54, "H", 100.0), (64, "L", 94.0)])
        self.assertIsNotNone(vcp_candidate(df, piv))
        df, piv = vcp_frame_and_pivots(
            [(33, "H", 100.0), (43, "L", 88.0),
             (53, "H", 100.0), (63, "L", 94.0)])
        self.assertIsNone(vcp_candidate(df, piv))

    def test_vcp_first_depth_boundary_300_pass_299_fail(self):
        # First depth exactly 3.00% passes min_first_depth; 2.99% fails.
        # Second depth 2% shrinks (<=0.8x first) and is <=10% in both.
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 97.0),
             (60, "H", 100.0), (70, "L", 98.0)])
        cand = vcp_candidate(df, piv)
        self.assertIsNotNone(cand)
        self.assertEqual(cand["contractions"], [0.03, 0.02])
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 97.01),
             (60, "H", 100.0), (70, "L", 98.0)])
        self.assertIsNone(vcp_candidate(df, piv))

    def test_vcp_high_retention_boundary_0850_pass_0849_fail(self):
        # Last high exactly 85.0 = 0.85 x first high passes; 84.9 fails.
        # Depths 12% -> 6% in both (79.9 = 85*0.94, 79.806 = 84.9*0.94).
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 88.0),
             (60, "H", 85.0), (70, "L", 79.9)])
        self.assertIsNotNone(vcp_candidate(df, piv))
        df, piv = vcp_frame_and_pivots(
            [(40, "H", 100.0), (50, "L", 88.0),
             (60, "H", 84.9), (70, "L", 79.806)])
        self.assertIsNone(vcp_candidate(df, piv))

    def test_synthetic_vcp_confirmed(self):
        df = synthetic_vcp()
        cand = vcp_candidate(df, confirmed_pivots(df))
        self.assertIsNotNone(cand)
        self.assertEqual(len(cand["contractions"]), 3)
        pat = evaluate_pattern(df, trend_ok=True)
        self.assertEqual(pat["pattern"], "VCP")
        self.assertEqual(pat["state"], "confirmed")
        self.assertGreaterEqual(pat["confirm_vol_ratio"], 1.4)

    def test_weak_then_upgrade(self):
        df = synthetic_vcp(breakout_close=101, breakout_vol=600)
        pat = evaluate_pattern(df, trend_ok=True)
        self.assertEqual(pat["state"], "weak_breakout")
        df2 = pd.concat([df, pd.DataFrame([{
            "open": 101, "high": 102.1, "low": 100.9, "close": 102,
            "volume": 3000}])], ignore_index=True)
        pat2 = evaluate_pattern(df2, trend_ok=True)
        self.assertEqual(pat2["state"], "confirmed")
        self.assertGreater(pat2["confirmed_idx"], pat2["triggered_idx"])

    def test_not_uptrend_label(self):
        pat = evaluate_pattern(synthetic_vcp(), trend_ok=False)
        self.assertEqual(pat["state"], "similar_not_uptrend")
        self.assertIn("未處上升趨勢", pat["label"])

    def test_insufficient_vs_no_setup(self):
        short = synthetic_vcp().head(30)
        self.assertEqual(evaluate_pattern(short, True)["state"],
                         "insufficient_data")
        flat = pd.DataFrame({"open": [50] * 100, "high": [50.1] * 100,
                             "low": [49.9] * 100, "close": [50] * 100,
                             "volume": [1000] * 100})
        self.assertEqual(evaluate_pattern(flat, True)["state"], "no_setup")

    def test_atr_and_levels(self):
        df = synthetic_vcp()
        self.assertGreater(atr_wilder(df).iloc[-1], 0)
        lv = chart_levels(df)
        self.assertEqual(lv["status"], "ok")
        self.assertTrue(lv["zones"] or lv["lines"])


if __name__ == "__main__":
    unittest.main()
