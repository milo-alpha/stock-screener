import unittest
from screener.sentiment_fetch import CNN_COMPONENT_KEYS
from screener.sentiment_replica import (_rolling_extreme, _z_score,
                                        muse_proxy_v2)


class TestSentimentV2(unittest.TestCase):
    def test_rolling_extreme_prior_window(self):
        vals = [1.0, 5.0, 2.0, 3.0, 4.0]
        self.assertEqual(_rolling_extreme(vals, 3, True),
                         [None, None, None, 5.0, 5.0])
        self.assertEqual(_rolling_extreme(vals, 3, False),
                         [None, None, None, 1.0, 2.0])

    def test_z_score_direction_and_clip(self):
        vals = [0.0] * 100 + [10.0]
        self.assertEqual(_z_score(vals, 100, 1), 100.0)
        self.assertEqual(_z_score(vals, 100, -1), 0.0)
        self.assertIsNone(_z_score([1.0] * 10, 9, 1))

    def test_v2_synthetic_equal_weight(self):
        n = 400
        dates = [f"2025-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}"
                 for i in range(n)]
        # unique increasing-ish labels are enough for alignment in-module
        dates = [f"d{i:04d}" for i in range(n)]

        def bars(close, vol=1000.0):
            return {"dates": dates, "close": close,
                    "high": [c * 1.01 for c in close],
                    "low": [c * 0.99 for c in close],
                    "volume": [vol] * n}
        bench = bars([100.0 + i * 0.05 for i in range(n)])
        pool = {f"S{j}": bars([50.0 + i * 0.02 + j for i in range(n)])
                for j in range(120)}
        cnn = {"components": {k: {"score": 50.0, "history": [
            {"date": d, "raw": 0.8} for d in dates]}
            for k in CNN_COMPONENT_KEYS},
            "historyAll": [{"date": d, "score": 50.0} for d in dates]}
        v2 = muse_proxy_v2(pool, bench, bars([20.0] * n),
                           {"HYG": bars([80.0] * n),
                            "IEF": bars([100.0] * n),
                            "TLT": bars([90.0] * n)}, cnn)
        self.assertEqual(v2["version"], "muse.sentiment.v2")
        self.assertFalse(v2["isCnn"])
        self.assertEqual(len(v2["components"]), 7)
        self.assertIsNotNone(v2["score"])
        self.assertIn("非 CNN 官方", v2["caveat"])


if __name__ == "__main__":
    unittest.main()
