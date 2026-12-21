import unittest
from screener.sentiment_fetch import _parse_fred_csv, CNN_COMPONENT_KEYS
from screener.sentiment_replica import _pct_rank, muse_proxy_v3


class TestSentimentV3(unittest.TestCase):
    def test_pct_rank_midrank_ties_and_invert(self):
        vals = [1.0] * 50 + [2.0] * 50  # current=2: below50 equal50
        self.assertEqual(_pct_rank(vals, 99, 1), 75.0)
        self.assertEqual(_pct_rank(vals, 99, -1), 25.0)
        self.assertEqual(_pct_rank([5.0] * 100, 99, 1), 50.0)
        self.assertIsNone(_pct_rank([1.0] * 59, 58, 1))  # min 60 obs
        # window is trailing 252: ancient extremes drop out
        vals = [100.0] * 100 + [1.0] * 252
        self.assertEqual(_pct_rank(vals, 351, 1), 50.0)

    def test_parse_fred_csv(self):
        text = ("observation_date,BAMLH0A0HYM2,BAMLC0A0CM\n"
                "2026-12-11,3.10,0.90\n2026-12-12,.,0.91\n"
                "2026-12-14,3.40,0.95\n")
        pts = _parse_fred_csv(text)
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[-1]["spread"], 2.45)
        self.assertEqual(_parse_fred_csv(""), [])

    def _synthetic(self, fred):
        n = 400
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
        return muse_proxy_v3(pool, bench, bars([20.0] * n),
                             {"HYG": bars([80.0] * n),
                              "IEF": bars([100.0] * n),
                              "TLT": bars([90.0] * n)}, cnn, fred=fred)

    def test_v3_fred_spread_and_fallback_labelling(self):
        fred = {"points": [{"date": f"d{i:04d}", "hy": 4.0, "ig": 1.0,
                            "spread": 3.0} for i in range(400)]}
        v3 = self._synthetic(fred)
        self.assertEqual(v3["version"], "muse.sentiment.v3")
        self.assertEqual(v3["junkBondSource"], "FRED HY-IG OAS spread")
        self.assertIn("BAMLH0A0HYM2",
                      v3["components"]["junkBond"]["definition"])
        self.assertIn("Summation", v3["components"]["breadth"]["definition"])
        self.assertIsNotNone(v3["score"])
        fb = self._synthetic(None)
        self.assertIn("fallback", fb["junkBondSource"])
        self.assertIn("FALLBACK", fb["components"]["junkBond"]["definition"])

    def test_v3_publish_gate_min_5(self):
        # no pool/extras/vix/cnn: only momentum computable -> unpublished
        n = 400
        dates = [f"d{i:04d}" for i in range(n)]
        bench = {"dates": dates,
                 "close": [100.0 + i * 0.05 for i in range(n)],
                 "high": [101.0] * n, "low": [99.0] * n,
                 "volume": [1000.0] * n}
        v3 = muse_proxy_v3({}, bench, None, {}, None, fred=None)
        self.assertLess(v3["componentsAvailable"], 5)
        self.assertIsNone(v3["score"])


if __name__ == "__main__":
    unittest.main()
