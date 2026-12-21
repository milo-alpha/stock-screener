import json, unittest
from datetime import datetime, timezone
from pathlib import Path
from screener import rules as R
from screener.edgar import eps_growth_c, annual_a, select_facts
from screener.scan import finviz_url, spark20

FIX = json.loads((Path(__file__).parent / "fixtures/phase1_fixture.json").read_text())
CUTOFF = datetime.fromisoformat(FIX["evidenceCutoffAt"])


def closes_from_quarter_returns(rets, start=100.0):
    """253 closes whose 4 segment returns (recent..old) equal rets."""
    pts = [start]
    for r in reversed(rets):
        pts.append(pts[-1] * (1 + r))
    # pts: p0,p63,p126,p189,p252 ; interpolate linearly in log space
    import math
    closes = []
    for seg in range(4):
        a, b = math.log(pts[seg]), math.log(pts[seg + 1])
        for i in range(63):
            closes.append(math.exp(a + (b - a) * i / 63))
    closes.append(pts[4])
    assert len(closes) == 253
    return closes


class TestRS(unittest.TestCase):
    def test_fixture_example(self):
        c = closes_from_quarter_returns(FIX["rs_case"]["quarter_returns"])
        self.assertAlmostEqual(R.rs_raw_from_closes(c), FIX["rs_case"]["expected_raw"], places=9)

    def test_rating_79_of_101(self):
        # 101 tickers, raw scores strictly increasing; rank 81 ascending -> rating 79
        universe = [f"T{i}" for i in range(101)]
        closes, liq = {}, {}
        for i, t in enumerate(universe):
            closes[t] = closes_from_quarter_returns([i * 0.001] * 4)
            liq[t] = 50_000_000
        out = R.muse_rs(universe, closes, liq)
        self.assertEqual(out["status"], "ok")
        target = universe[80]  # 81st ascending
        self.assertAlmostEqual(out["ratings"][target]["percentile"], 80.0)
        self.assertEqual(out["ratings"][target]["rating"], 79)

    def test_publish_gate_99(self):
        universe = [f"T{i}" for i in range(99)]
        closes = {t: closes_from_quarter_returns([0.01] * 4) for t in universe}
        liq = {t: 50_000_000 for t in universe}
        out = R.muse_rs(universe, closes, liq)
        self.assertEqual(out["status"], "insufficient_coverage")
        self.assertEqual(out["ratings"], {})

    def test_publish_gate_coverage_79pct(self):
        universe = [f"T{i}" for i in range(200)]
        closes, liq = {}, {}
        for i, t in enumerate(universe):
            closes[t] = closes_from_quarter_returns([0.01] * 4)
            liq[t] = 50_000_000 if i < 158 else None  # 158/200 = 79% in R
        out = R.muse_rs(universe, closes, liq)
        self.assertEqual(out["status"], "insufficient_coverage")
        self.assertEqual(out["counts"]["rsCoverageDenominator"], 200)
        self.assertEqual(out["counts"]["rsEligible"], 158)

    def test_illiquid_excluded_from_T_unknown_liquidity_stays(self):
        universe = [f"T{i}" for i in range(150)]
        closes = {t: closes_from_quarter_returns([0.01] * 4) for t in universe}
        liq = {t: 50_000_000 for t in universe}
        liq["T0"] = 1_000_000   # proven illiquid -> out of T
        liq["T1"] = None        # unknown -> in T, not R
        closes["T2"] = closes["T2"][:100]  # proven short history -> out of T
        out = R.muse_rs(universe, closes, liq)
        self.assertEqual(out["counts"]["universeSize"], 150)
        self.assertEqual(out["counts"]["rsCoverageDenominator"], 148)
        self.assertEqual(out["counts"]["rsEligible"], 147)


def bars_from_closes(closes, volumes=None):
    n = len(closes)
    return {"close": closes, "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "volume": volumes or [1_000_000] * n}


class TestBaseHigh(unittest.TestCase):
    def _bars(self, case):
        # 60 flat closes at 100, then engineer B(t-1), B(t)
        closes = [100.0] * 58
        closes.append(101.0 if case["B_t_1"] else 100.0)      # t-1
        closes.append(102.0 if case["B_t"] else 100.0)        # t (equal pivot if not B)
        vols = [1_000_000] * 59
        vr = case["volume_ratio"]
        vols.append(None if vr is None else int(1_000_000 * vr))
        return bars_from_closes(closes, vols)

    def test_fixture_cases(self):
        for case in FIX["base_high_cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(R.base_high(self._bars(case))["status"], case["expected"])

    def test_insufficient_bars_unknown(self):
        self.assertEqual(R.base_high(bars_from_closes([100.0] * 30))["status"], "unknown")


class TestMinervini(unittest.TestCase):
    def test_uptrend_passes(self):
        closes = [100 + i * 0.5 for i in range(300)]
        out = R.minervini(bars_from_closes(closes), rs_rating=85)
        self.assertEqual(out["status"], "pass", out["rules"])

    def test_short_history_per_item_unknown(self):
        closes = [100 + i * 0.5 for i in range(60)]
        out = R.minervini(bars_from_closes(closes), rs_rating=None)
        self.assertEqual(out["rules"]["price_above_50"]["status"], "pass")
        self.assertEqual(out["rules"]["price_above_150_200"]["status"], "unknown")
        self.assertEqual(out["rules"]["relative_strength"]["status"], "unknown")


def fact(start, end, val, filed, fp="Q3", form="10-Q"):
    return {"start": start, "end": end, "val": val, "filed": filed, "fp": fp, "form": form, "fy": 2026}


class TestEdgar(unittest.TestCase):
    def test_comparable_quarter(self):
        facts = [fact("2025-07-01", "2025-09-30", 1.00, "2025-11-01"),
                 fact("2026-07-01", "2026-09-30", 1.30, "2026-11-01")]
        g, reason, _ = eps_growth_c(facts, CUTOFF)
        self.assertAlmostEqual(g, 0.30); self.assertIsNone(reason)

    def test_annual_plus_3q_only_unknown(self):
        facts = [fact("2026-01-01", "2026-12-31", 4.0, "2026-12-01", fp="FY", form="10-K"),
                 fact("2026-01-01", "2026-03-31", 1.0, "2026-05-01", fp="Q1"),
                 fact("2026-04-01", "2026-06-30", 1.0, "2026-08-01", fp="Q2"),
                 fact("2026-07-01", "2026-09-30", 1.0, "2026-11-01", fp="Q3")]
        # latest quarter Q3 has no prior-year Q3 -> unknown (no Q4 subtraction path)
        g, reason, _ = eps_growth_c(facts, CUTOFF)
        self.assertIsNone(g)

    def test_restatement_after_cutoff_uses_pre_cutoff(self):
        facts = [fact("2025-07-01", "2025-09-30", 1.00, "2025-11-01"),
                 fact("2026-07-01", "2026-09-30", 1.30, "2026-11-01"),
                 fact("2026-07-01", "2026-09-30", 9.99, "2027-02-01")]  # after cutoff
        g, _, ev = eps_growth_c(facts, CUTOFF)
        self.assertAlmostEqual(g, 0.30)
        self.assertEqual(ev["current"]["val"], 1.30)

    def test_same_timestamp_conflict_unknown(self):
        facts = [fact("2025-07-01", "2025-09-30", 1.00, "2025-11-01"),
                 fact("2026-07-01", "2026-09-30", 1.30, "2026-11-01"),
                 fact("2026-07-01", "2026-09-30", 1.40, "2026-11-01")]
        g, reason, _ = eps_growth_c(facts, CUTOFF)
        self.assertIsNone(g); self.assertEqual(reason, "same_timestamp_fact_conflict")

    def test_annual_a(self):
        facts = []
        for i, v in enumerate([1.0, 1.3, 1.7, 2.2]):
            y = 2022 + i
            facts.append(fact(f"{y}-01-01", f"{y}-12-31", v, f"{y+1}-02-15", fp="FY", form="10-K"))
        ok, reason, ev = annual_a(facts, CUTOFF)
        self.assertTrue(ok, ev)


class TestGrouping(unittest.TestCase):
    def test_fixture_labels(self):
        for case in FIX["can_slim_grouping"]:
            rules = {k: {"status": v} for k, v in case["rules"].items()}
            self.assertEqual(R.can_slim_label(rules), case["expected_label"])
            self.assertEqual(R.grouping(rules), "待補證據")  # never 完整通過 Phase 1

    def test_aggregate_na_removal(self):
        rules = {"a": {"status": "not_applicable"}, "b": {"status": "pass"}}
        self.assertEqual(R.aggregate(rules), "pass")
        self.assertEqual(R.aggregate({"a": {"status": "not_applicable"}}), "not_applicable")


class TestEnrichment(unittest.TestCase):
    def test_finviz_url(self):
        self.assertEqual(finviz_url("AAPL"),
                         "https://finviz.com/quote.ashx?t=AAPL")

    def test_spark20_last20_rounded(self):
        closes = [float(i) + 0.123 for i in range(30)]
        s = spark20(closes)
        self.assertEqual(len(s), 20)
        self.assertEqual(s[0], 10.12)
        self.assertEqual(s[-1], 29.12)

    def test_spark20_short_and_none(self):
        self.assertEqual(spark20([1.005, None, 2.0]), [1.0, 2.0])
        self.assertEqual(spark20([]), [])


if __name__ == "__main__":
    unittest.main()
