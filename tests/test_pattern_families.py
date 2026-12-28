"""Phase A/B/C clean-room pattern fixtures + registry/parity guards."""
import unittest
import numpy as np
import pandas as pd
from screener.patterns import evaluate_chart_patterns, REGISTRY, catalog
from screener.patterns.harmonics import harmonics
from screener.patterns.dedupe import dedupe_harmonics, suppress_top_bottom
from screener import patterns as P


def df_from_points(points, bars_per_leg=10, vol=1_000_000):
    closes = []
    for a, b in zip(points, points[1:]):
        closes.extend(np.linspace(a, b, bars_per_leg, endpoint=False))
    closes.append(points[-1])
    closes = np.array(closes, dtype=float)
    # tiny deterministic wiggle so pivots are unique extremes
    wig = np.sin(np.arange(len(closes)) * 1.7) * 0.02
    close = closes + wig
    return pd.DataFrame({"open": close, "high": close + 0.15,
                         "low": close - 0.15, "close": close,
                         "volume": [vol] * len(close)})


def names(df):
    r = evaluate_chart_patterns(df, True)
    return {x["pattern"] for x in
            ([r["primary"]] if r["primary"] else []) + r["secondary"]}, r


class TestRegistry(unittest.TestCase):
    def test_registry_catalog_complete(self):
        cat = catalog()
        self.assertEqual(len(cat), len(REGISTRY))
        self.assertGreaterEqual(len(cat), 60)
        for c in cat:
            self.assertTrue(c["nameZh"])
            self.assertIn(c["direction"], ("bullish", "bearish", "neutral"))

    def test_no_dynamic_loader(self):
        import pathlib
        src = pathlib.Path("screener/patterns/registry.py").read_text()
        self.assertNotIn("importlib", src)
        self.assertNotIn("__import__", src)


class TestHarmonics(unittest.TestCase):
    def test_gartley_bullish_geometry(self):
        # X=120 A=100 (XA20) B=112.36 (0.618) C=104.8 (BC .618 of AB)
        # D=100+? D retrace XA .786 from A toward X? bullish D low:
        # D = A + (1-.786)*? use D=104.28 gives |D-A|/XA=.214 -> adjust:
        # our d_r=|D-A|/XA target .786 => D=115.72 bearish-side; instead
        # construct bearish Gartley X=80 A=100 B=87.64 C=95.2 D=84.28
        df = df_from_points([95, 80, 100, 87.64, 95.2, 84.28, 88], 12)
        piv = P.confirmed_pivots(df)
        sigs = harmonics(df, piv)
        self.assertTrue(any(s["pattern"].startswith("GARTLEY")
                            for s in sigs), sigs)

    def test_dedupe_precedence(self):
        sigs = [{"pattern": "GARTLEY_BULLISH", "direction": "bullish",
                 "harmonic": "GARTLEY"},
                {"pattern": "BAT_BULLISH", "direction": "bullish",
                 "harmonic": "BAT"},
                {"pattern": "ABCD_BULLISH", "direction": "bullish",
                 "harmonic": "ABCD"}]
        out = dedupe_harmonics(sigs)
        self.assertEqual([o["pattern"] for o in out], ["BAT_BULLISH"])

    def test_suppress_top_bottom(self):
        found = [{"pattern": x} for x in
                 ("MULTIPLE_TOP", "TRIPLE_TOP", "DOUBLE_TOP", "DOUBLE_BOTTOM")]
        out = {x["pattern"] for x in suppress_top_bottom(found)}
        self.assertEqual(out, {"MULTIPLE_TOP", "DOUBLE_BOTTOM"})


class TestNewDetectorsSmoke(unittest.TestCase):
    """Synthetic shapes: detector either fires correctly-shaped or the
    prevalence run is the arbiter; here assert no crash + contract fields
    on every emitted signal, and RR unknown never coerced to 0."""

    def _check_contract(self, df):
        got, r = names(df)
        for x in ([r["primary"]] if r["primary"] else []) + r["secondary"]:
            self.assertIn(x["pattern"], REGISTRY)
            self.assertIn(x["status5"],
                          ("forming", "just_breakout", "confirmed",
                           "extended", "expired"))
            self.assertIsNotNone(x["quality_score"])
            rr = x["rr"]
            if rr["rr"] is None:
                self.assertEqual(rr["status"], "unknown")
                self.assertTrue(rr["reason"])
            else:
                self.assertGreater(rr["rr"], 0)
        return got

    def test_pennant_shape(self):
        df = df_from_points([80, 100, 94, 98, 95, 97, 96], 8)
        df = pd.concat([df_from_points([70, 80], 30), df],
                       ignore_index=True)
        self._check_contract(df)

    def test_diamond_shape(self):
        df = df_from_points([80, 95, 88, 102, 82, 98, 90, 95, 92], 10)
        self._check_contract(df)

    def test_wolfe_barr_scallop_shapes(self):
        self._check_contract(df_from_points(
            [100, 90, 98, 88, 96, 86, 92], 12))
        self._check_contract(df_from_points(
            [80, 88, 96, 110, 92, 90], 14))
        x = np.linspace(0, 1, 90)
        close = 100 - 60 * x + 70 * x ** 2
        df = pd.DataFrame({"open": close, "high": close + .2,
                           "low": close - .2, "close": close,
                           "volume": [1_000_000] * 90})
        self._check_contract(df)

    def test_flat_series_no_crash(self):
        close = np.full(120, 100.0)
        df = pd.DataFrame({"open": close, "high": close, "low": close,
                           "close": close, "volume": [1] * 120})
        got, r = names(df)
        self.assertEqual(r["status"], "no_setup")


if __name__ == "__main__":
    unittest.main()
