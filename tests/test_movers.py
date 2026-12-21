import unittest
from screener.scan import mover_fields, movers

class TestMovers(unittest.TestCase):
    def test_fields(self):
        f = mover_fields({"open":[10,11],"high":[10.5,12],"low":[9.5,10.8],
                          "close":[10,11.5],"volume":[100,200]})
        self.assertEqual(f, {"dayChangePct":15.0,"gapPct":10.0,
                             "rangePct":12.0,"dollarVolume":2300.0})
    def test_missing_is_none(self):
        f = mover_fields({"open":[],"high":[],"low":[],"close":[10],"volume":[]})
        self.assertTrue(all(v is None for v in f.values()))
    def test_rankings(self):
        def r(sym, chg, gap, vr, dist=None):
            return {"symbol":sym,"name":sym,"sector":"S","close":10,"rs":None,
                    "dayChangePct":chg,"gapPct":gap,"rangePct":1.0,
                    "dollarVolume":1000,"volumeRatio50":vr,
                    "pat":{"dist_pct":dist}}
        m = movers([r("A",5,4,2,-1.0), r("B",-3,-4,9,None), r("C",1,0,1,2.5)])
        self.assertEqual(m["topGainers"][0]["symbol"],"A")
        self.assertEqual(m["topLosers"][0]["symbol"],"B")
        self.assertEqual(m["volumeSurge"][0]["symbol"],"B")
        self.assertEqual(m["gapDown"][0]["symbol"],"B")
        self.assertEqual([x["symbol"] for x in m["nearPivotMovers"]],["A","C"])
        self.assertEqual(m["coverage"]["dayChangePct"],3)

if __name__ == "__main__":
    unittest.main()
