"""Counting contract muse.pattern_counting.v1: canonical type, source
version, unit, primary rule, threshold, visibility; v2->v4 catalog
mapping; double-top/bottom suppression lineage; VCP state vocabulary."""
import unittest

from screener.patterns import (
    ACTIVE_PAT_STATES, CANONICAL_PAT_STATES, LEGACY_CHARTPAT_V2_TYPES,
    LEGACY_TO_CANONICAL, REGISTRY, TYPE_ALIASES, canonical_pat_state,
    canonical_type, catalog, count_patterns, counting_spec,
    suppress_top_bottom, suppress_top_bottom_with_lineage)


class TestCatalogMapping(unittest.TestCase):
    def test_v2_has_17_types_all_mapped_to_registry(self):
        self.assertEqual(len(LEGACY_CHARTPAT_V2_TYPES), 17)
        self.assertEqual(set(LEGACY_TO_CANONICAL),
                         set(LEGACY_CHARTPAT_V2_TYPES))
        for canon, _rel in LEGACY_TO_CANONICAL.values():
            for c in canon:
                self.assertIn(c, REGISTRY)

    def test_splits_and_suppression_relations(self):
        self.assertEqual(LEGACY_TO_CANONICAL["CHANNEL"][1], "split")
        self.assertEqual(len(LEGACY_TO_CANONICAL["CHANNEL"][0]), 3)
        self.assertEqual(
            LEGACY_TO_CANONICAL["SYMMETRIC_TRIANGLE"][1], "split")
        self.assertTrue(LEGACY_TO_CANONICAL["DOUBLE_TOP"][1]
                        .startswith("suppressed_by:"))
        identity = [t for t, (_c, r) in LEGACY_TO_CANONICAL.items()
                    if r == "identity"]
        self.assertEqual(len(identity), 13)

    def test_catalog_65_with_legacy_annotation(self):
        cat = catalog()
        self.assertEqual(len(cat), 65)
        self.assertEqual(len(cat), len(REGISTRY))
        annotated = [c for c in cat if c["legacyChartPatV2"]]
        # 17 v2 types -> 21 canonical (two 1->3 splits), 44 new in v4
        self.assertEqual(len(annotated), 21)
        self.assertEqual(len(cat) - len(annotated), 44)
        wedge = [c for c in cat if c["pattern"] == "WEDGE"]
        self.assertEqual(wedge, [])  # alias only, never a tile/count
        self.assertEqual(TYPE_ALIASES["WEDGE"],
                         ("RISING_WEDGE", "FALLING_WEDGE"))
        self.assertIsNone(canonical_type("WEDGE"))
        self.assertIsNone(canonical_type("NOPE"))


class TestSuppressionLineage(unittest.TestCase):
    def test_double_top_lineage_multiple_beats_triple(self):
        found = [{"pattern": x, "status": "candidate"}
                 for x in ("MULTIPLE_TOP", "TRIPLE_TOP", "DOUBLE_TOP",
                           "DOUBLE_BOTTOM")]
        kept, suppressed = suppress_top_bottom_with_lineage(found)
        self.assertEqual({x["pattern"] for x in kept},
                         {"MULTIPLE_TOP", "DOUBLE_BOTTOM"})
        by = {x["pattern"]: x["suppressed_by"] for x in suppressed}
        self.assertEqual(by, {"TRIPLE_TOP": "MULTIPLE_TOP",
                              "DOUBLE_TOP": "MULTIPLE_TOP"})
        # legacy wrapper unchanged
        self.assertEqual({x["pattern"] for x in suppress_top_bottom(found)},
                         {"MULTIPLE_TOP", "DOUBLE_BOTTOM"})

    def test_double_suppressed_by_triple_alone(self):
        kept, suppressed = suppress_top_bottom_with_lineage(
            [{"pattern": "TRIPLE_BOTTOM"}, {"pattern": "DOUBLE_BOTTOM"}])
        self.assertEqual([x["pattern"] for x in kept], ["TRIPLE_BOTTOM"])
        self.assertEqual(suppressed[0]["suppressed_by"], "TRIPLE_BOTTOM")


class TestCounting(unittest.TestCase):
    ROWS = [
        {"symbol": "A", "signals": [
            {"pattern": "DOUBLE_TOP", "status5": "forming",
             "quality": 70, "primary": True},
            {"pattern": "DOUBLE_TOP", "status5": "forming",
             "quality": 70},
            {"pattern": "WEDGE", "status5": "forming", "quality": 99}]},
        {"symbol": "B", "signals": [
            {"pattern": "DOUBLE_TOP", "status5": "expired",
             "quality": None, "primary": True}]},
    ]

    def test_signals_vs_stocks_unit(self):
        sig = count_patterns(self.ROWS, counting_spec(unit="signals"))
        stk = count_patterns(self.ROWS, counting_spec(unit="stocks"))
        self.assertEqual(sig["counts"], {"DOUBLE_TOP": 3})
        self.assertEqual(stk["counts"], {"DOUBLE_TOP": 2})
        self.assertEqual(sig["unmapped"], {"WEDGE": 1})
        self.assertEqual(sig["denominator_stocks"], 2)
        self.assertEqual(sig["spec"]["source_version"],
                         "muse.chart_patterns.v4")
        self.assertEqual(sig["spec"]["visibility"], "shadow")

    def test_primary_only_is_stocks_and_names_rule(self):
        out = count_patterns(
            self.ROWS, counting_spec(unit="stocks", primary_only=True))
        self.assertEqual(out["counts"], {"DOUBLE_TOP": 2})
        self.assertIn("chartpat_rank_v1", out["spec"]["primary_rule"])
        with self.assertRaises(ValueError):
            counting_spec(unit="signals", primary_only=True)

    def test_threshold_unknown_quality_never_passes(self):
        out = count_patterns(self.ROWS, counting_spec(min_quality=60))
        self.assertEqual(out["counts"], {"DOUBLE_TOP": 2})  # B unknown out
        out = count_patterns(
            self.ROWS, counting_spec(statuses=["forming"]))
        self.assertEqual(out["counts"], {"DOUBLE_TOP": 2})

    def test_bad_unit_or_visibility_rejected(self):
        with self.assertRaises(ValueError):
            counting_spec(unit="rows")
        with self.assertRaises(ValueError):
            counting_spec(visibility="hidden")


class TestVcpStateVocabulary(unittest.TestCase):
    def test_canonical_states_and_alias_input_only(self):
        self.assertIn("confirmed", CANONICAL_PAT_STATES)
        self.assertNotIn("confirmed_breakout", CANONICAL_PAT_STATES)
        self.assertEqual(canonical_pat_state("confirmed_breakout"),
                         "confirmed")
        self.assertEqual(canonical_pat_state("weak"), "weak_breakout")
        self.assertEqual(canonical_pat_state("confirmed"), "confirmed")
        # unknown passes through, never coerced
        self.assertEqual(canonical_pat_state("brand_new"), "brand_new")
        self.assertEqual(ACTIVE_PAT_STATES,
                         ("candidate", "weak_breakout", "confirmed"))


if __name__ == "__main__":
    unittest.main()
