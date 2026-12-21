import unittest
from screener.core.evaluator import State,evaluate_and,evaluate_or
from screener.core.volatility import common_date_curve
from screener.core.swings import confirmed_swings
class T(unittest.TestCase):
 def test_and(self):
  self.assertEqual(evaluate_and([(State.PASS,True),(State.NA,True)]),State.NA)
  self.assertEqual(evaluate_and([(State.PASS,True),(State.NA,False)]),State.PASS)
  self.assertEqual(evaluate_and([(State.FAIL,True),(State.UNKNOWN,True)]),State.FAIL)
 def test_or(self):
  self.assertEqual(evaluate_or([(State.FAIL,True),(State.PASS,True)]),State.PASS)
 def test_curve(self):
  c=common_date_curve({"VIX9D":{"2026-12-17":22,"2026-12-18":23},"VIX":{"2026-12-17":19},"VIX3M":{"2026-12-17":21}})
  self.assertEqual(c["common_date"],"2026-12-17"); self.assertEqual(c["front_slope"],3)
 def test_swing(self):
  bars=[{"high":h,"low":h-1,"date":str(i)} for i,h in enumerate([8,9,12,10,9])]
  s=confirmed_swings(bars); self.assertEqual(s[0]["confirmed_index"],4)
if __name__=="__main__": unittest.main()
from screener.core.patterns_sr import horizontal_sr,multiple_top_bottom
class T2(unittest.TestCase):
 def test_sr(self):
  bars=[{"high":100+((i%10==5)*5),"low":90,"close":95} for i in range(60)]
  self.assertIsInstance(horizontal_sr(bars),list)
