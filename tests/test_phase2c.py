import json, tempfile, unittest
from pathlib import Path
from screener.scan import volume_ratio50, s_modes, catalyst_proxy, rankings
from screener.sentiment_replica import breadth, muse_proxy
from screener.events import upsert_events
from screener.rules import rule, PASS, FAIL

class TestPhase2c(unittest.TestCase):
    def test_volume_ratio50_all(self):
        bars={"volume":[100.0]*50+[200.0]}
        self.assertEqual(volume_ratio50(bars),2.0)
        self.assertIsNone(volume_ratio50({"volume":[1,2]}))
    def test_s_modes_recent(self):
        bars={"close":[100.0]*60}
        pat={"state":"confirmed","pivot":95.0,"invalidation":90.0,
             "confirmed_idx":57,"confirm_vol_ratio":1.6}
        sm=s_modes(bars,pat,rule(FAIL))
        self.assertEqual(sm["pattern"]["status"],"pass")
        self.assertEqual(sm["recent_breakout"]["status"],"pass")  # age2
        pat["confirmed_idx"]=50
        self.assertEqual(s_modes(bars,pat,rule(FAIL))["recent_breakout"]["status"],"fail")
    def test_catalyst_proxy(self):
        f=[{"filingDate":"2026-12-10","items":"2.02,9.01","accession":"x"}]
        self.assertTrue(catalyst_proxy(f,"2026-12-14")["recent8k"])
        self.assertFalse(catalyst_proxy(f,"2026-12-14",window_days=2)["recent8k"])
    def test_breadth_proxy(self):
        bars={f"S{i}":{"close":[100.0]*260,"high":[101.0]*260,"low":[99.0]*260} for i in range(3)}
        br=breadth(bars); self.assertEqual(br["poolSize"],3)
        pr=muse_proxy([100.0]*130,br,[20.0])
        self.assertFalse(pr["isCnn"]); self.assertIsNotNone(pr["score"])
    def test_events_idempotent_paper_null(self):
        res=[{"symbol":"AAA","pat":{"pattern":"VCP","state":"confirmed","pivot":95.0,
              "invalidation":90.0,"triggered_at":"2026-12-14","confirmed_at":"2026-12-14",
              "confirm_vol_ratio":1.6}}]
        bars={"AAA":{"dates":["2026-12-14"],"close":[100.0]}}
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"events.json"
            a=upsert_events(res,bars,"2026-12-14",path=path)
            b=upsert_events(res,bars,"2026-12-14",path=path)
            self.assertEqual(a["totalEvents"],1); self.assertEqual(b["totalEvents"],1)
            ev=json.loads(path.read_text())["events"][0]
            self.assertIsNone(ev["paper"]["return_5d"])
    def test_rankings(self):
        res=[{"symbol":"A","name":"a","sector":"Tech","close":10,"rs":{"rating":90},
              "volumeRatio50":2.0,"minervini":{"status":"pass"},
              "pat":{"dist_pct":-1.0},"can_slim":{"evidence":{"S":{}}}}]
        rk=rankings(res); self.assertEqual(rk["top10ByRs"][0]["symbol"],"A")
        self.assertEqual(rk["sectorStrength"][0]["medianRs"],90)
if __name__=="__main__": unittest.main()
