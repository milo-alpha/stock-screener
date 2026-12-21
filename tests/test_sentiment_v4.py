import unittest
from screener.sentiment_replica import (_logistic_score, _raw_series,
                                        muse_proxy_v4, select_primary)


class TestV4(unittest.TestCase):
    def test_logistic_bounds_and_midpoint(self):
        vals = [float(i % 7) for i in range(300)]
        mid = _logistic_score(vals, 299, 1)
        self.assertTrue(0 < mid < 100)
        crash = vals + [-50.0]
        low = _logistic_score(crash, 300, 1)
        self.assertTrue(0 < low < 25)  # no saturation to exactly 0
        self.assertIsNone(_logistic_score([None] * 10, 9, 1))
        self.assertIsNone(_logistic_score([1.0] * 30, 29, 1))  # <60 obs

    def test_primary_cnn_default(self):
        p = select_primary({"score": 23.66, "rating": "extreme fear",
                            "timestamp": "t"},
                           {"score": 13.2, "rating": "extreme fear"})
        self.assertEqual(p["source"], "cnn")
        self.assertFalse(p["cnnUnavailable"])

    def test_primary_replica_when_cnn_stale_or_missing(self):
        for cnn in ({"score": 23.66, "staleCacheError": "boom"},
                    {"score": None, "error": "boom"}, None):
            p = select_primary(cnn, {"score": 13.2,
                                     "rating": "extreme fear",
                                     "label": "replica", "asOf": "2026-12-14"})
            self.assertEqual(p["source"], "replica")
            self.assertTrue(p["cnnUnavailable"])
            self.assertEqual(p["score"], 13.2)

    def test_junk_and_safe_haven_feeds_decoupled(self):
        # Regression 2026-12-16: HYG/IEF/TLT cache ended a session before
        # the benchmark and the coupled condition dropped safeHaven even
        # where SPX+TLT were present (and vice versa for junk).
        n = 30
        dates = [f"2026-01-{i + 1:02d}" for i in range(n)]
        bench = {"dates": dates, "close": [100.0 + i for i in range(n)]}
        flat = {"dates": dates, "close": [50.0] * n}
        # TLT present, HYG/IEF missing -> safe computed, junk None
        _, raw = _raw_series({}, bench, None, {"TLT": flat}, None)
        self.assertIsNotNone(raw["safeHaven"][-1])
        self.assertIsNone(raw["junkBond"][-1])
        # HYG/IEF present, TLT missing -> junk computed, safe None
        _, raw = _raw_series({}, bench, None,
                             {"HYG": flat, "IEF": flat}, None)
        self.assertIsNotNone(raw["junkBond"][-1])
        self.assertIsNone(raw["safeHaven"][-1])

    def test_v4_empty_inputs_guard(self):
        out = muse_proxy_v4({}, None)
        self.assertEqual(out["version"], "muse.sentiment.v4")
        self.assertIsNone(out["score"])


if __name__ == "__main__":
    unittest.main()
