import unittest
from screener.scan import index_card, sector_heatmap, quick_screener, dashboard


def bars(dates, closes):
    return {"dates": dates, "close": closes}


class TestDashboard(unittest.TestCase):
    def test_index_aligned_to_asof_no_future(self):
        b = bars(["2026-12-11", "2026-12-14", "2026-12-16"], [100.0, 110.0, 999.0])
        c = index_card("SPX", "S&P 500", "^GSPC", b, as_of="2026-12-14")
        self.assertEqual((c["close"], c["dayChange"], c["dayChangePct"], c["date"]),
                         (110.0, 10.0, 10.0, "2026-12-14"))
        self.assertEqual(c["spark20"], [100.0, 110.0])
        self.assertEqual(c["status"], "ok")

    def test_index_missing_and_stale(self):
        self.assertEqual(index_card("DXY", "US Dollar Index", "DX-Y.NYB", None)["status"],
                         "missing")
        c = index_card("VIX", "VIX", "^VIX",
                       bars(["2026-12-10", "2026-12-11"], [20.0, 22.0]),
                       as_of="2026-12-14")
        self.assertEqual(c["status"], "stale_vs_asOf")
        self.assertEqual(c["dayChangePct"], 10.0)

    def _row(self, sym, sector, chg, rs, minv="fail", label="不符合", rules=None):
        return {"symbol": sym, "name": sym, "sector": sector, "close": 10,
                "dayChangePct": chg, "rs": {"rating": rs} if rs else None,
                "volumeRatio50": 1.0, "pat": {"dist_pct": None},
                "minervini": {"status": minv},
                "can_slim": {"label": label, "rules": rules or
                             {k: "fail" for k in "CANSLIM"}}}

    def test_sector_heatmap_median_sorted(self):
        rows = [self._row("A", "Tech", 3.0, 90), self._row("B", "Tech", 1.0, 80),
                self._row("C", "Energy", -2.0, 40), self._row("D", "Energy", None, None)]
        h = sector_heatmap(rows)
        self.assertEqual([x["sector"] for x in h], ["Tech", "Energy"])
        self.assertEqual((h[0]["count"], h[0]["medianDayChangePct"], h[0]["medianRs"]),
                         (2, 2.0, 85.0))
        self.assertEqual((h[1]["count"], h[1]["changeCount"]), (2, 1))

    def test_quick_screener_honest_can_slim(self):
        ok_rules = {k: "pass" for k in "CANSLM"}
        ok_rules["I"] = "unknown"
        rows = [self._row("A", "Tech", 1.0, 99, minv="pass",
                          label="可評估項全通過；I 待補", rules=ok_rules),
                self._row("B", "Tech", 1.0, 90)]
        q = quick_screener(rows, {"vcpCandidates": 3, "cupHandleCandidates": 0})
        self.assertEqual(q["minervini8of8"], 1)
        self.assertEqual(q["canSlimEvaluableCompletePass"], 1)
        self.assertEqual(q["canSlimEvaluable"], 2)
        self.assertIn("enforced", q["canSlimLabel"])
        self.assertEqual(q["canSlimCompletePass"], 0)
        self.assertIsNone(q["custom"])

    def test_dashboard_rs_top3(self):
        rows = [self._row(s, "Tech", 1.0, rs)
                for s, rs in (("A", 99), ("B", 98), ("C", 97), ("D", 96))]
        d = dashboard(rows, {}, "2026-12-14", {"vcpCandidates": 0,
                                               "cupHandleCandidates": 0})
        self.assertEqual([x["symbol"] for x in d["rsTop3"]], ["A", "B", "C"])
        self.assertEqual(len(d["indices"]), 5)
        self.assertTrue(all(x["status"] == "missing" for x in d["indices"]))


if __name__ == "__main__":
    unittest.main()
