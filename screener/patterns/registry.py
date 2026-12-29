"""Explicit pattern registry — no dynamic loader. Every tile/detector
is listed with family + direction; a detector cannot silently vanish
or overwrite another. Version per family."""
from __future__ import annotations
from .contract import _CHART_ZH

FAMILY_VERSION = "muse.patterns.family.v1"
# pattern -> (family, direction)
REGISTRY = {
    "VCP": ("vcp", "bullish"), "CUP_HANDLE": ("cup", "bullish"),
    "INVERSE_CUP_HANDLE": ("cup", "bearish"),
    "ASCENDING_SCALLOP": ("cup", "bullish"),
    "DESCENDING_SCALLOP": ("cup", "bearish"),
    "DOUBLE_BOTTOM": ("reversal", "bullish"),
    "DOUBLE_TOP": ("reversal", "bearish"),
    "TRIPLE_BOTTOM": ("reversal", "bullish"),
    "TRIPLE_TOP": ("reversal", "bearish"),
    "MULTIPLE_BOTTOM": ("reversal", "bullish"),
    "MULTIPLE_TOP": ("reversal", "bearish"),
    "HEAD_SHOULDERS": ("reversal", "bearish"),
    "INVERSE_HEAD_SHOULDERS": ("reversal", "bullish"),
    "COMPLEX_HEAD_SHOULDERS": ("reversal", "bearish"),
    "COMPLEX_INVERSE_HEAD_SHOULDERS": ("reversal", "bullish"),
    "ROUNDING_BOTTOM": ("reversal", "bullish"),
    "ROUNDING_TOP": ("reversal", "bearish"),
    "BULL_FLAG": ("continuation", "bullish"),
    "BEAR_FLAG": ("continuation", "bearish"),
    "BULL_PENNANT": ("continuation", "bullish"),
    "BEAR_PENNANT": ("continuation", "bearish"),
    "HIGH_TIGHT_FLAG": ("continuation", "bullish"),
    "ASCENDING_TRIANGLE": ("triangles_wedges", "bullish"),
    "DESCENDING_TRIANGLE": ("triangles_wedges", "bearish"),
    "SYMMETRIC_TRIANGLE": ("triangles_wedges", "neutral"),
    "SYMMETRIC_TRIANGLE_BULLISH": ("triangles_wedges", "bullish"),
    "SYMMETRIC_TRIANGLE_BEARISH": ("triangles_wedges", "bearish"),
    "RISING_WEDGE": ("triangles_wedges", "bearish"),
    "FALLING_WEDGE": ("triangles_wedges", "bullish"),
    "BROADENING_TOP": ("triangles_wedges", "neutral"),
    "BROADENING_BOTTOM": ("triangles_wedges", "neutral"),
    "BROADENING_RIGHT_ANGLED_ASCENDING": ("triangles_wedges", "neutral"),
    "BROADENING_RIGHT_ANGLED_DESCENDING": ("triangles_wedges", "neutral"),
    "BROADENING_WEDGE_ASCENDING": ("triangles_wedges", "neutral"),
    "BROADENING_WEDGE_DESCENDING": ("triangles_wedges", "neutral"),
    "RECTANGLE": ("channels_ranges", "neutral"),
    "CHANNEL": ("channels_ranges", "neutral"),
    "CHANNEL_UP": ("channels_ranges", "neutral"),
    "CHANNEL_DOWN": ("channels_ranges", "neutral"),
    "HORIZONTAL_SUPPORT": ("channels_ranges", "bullish"),
    "HORIZONTAL_RESISTANCE": ("channels_ranges", "bearish"),
    "TL_SUPPORT": ("channels_ranges", "bullish"),
    "TL_RESISTANCE": ("channels_ranges", "bearish"),
    "PIPE_TOP": ("exotic", "bearish"), "PIPE_BOTTOM": ("exotic", "bullish"),
    "HORN_TOP": ("exotic", "bearish"), "HORN_BOTTOM": ("exotic", "bullish"),
    "ISLAND_REVERSAL_TOP": ("exotic", "bearish"),
    "ISLAND_REVERSAL_BOTTOM": ("exotic", "bullish"),
    "DIAMOND_TOP": ("exotic", "bearish"),
    "DIAMOND_BOTTOM": ("exotic", "bullish"),
    "WOLFE_WAVE_BULLISH": ("exotic", "bullish"),
    "WOLFE_WAVE_BEARISH": ("exotic", "bearish"),
    "BARR_TOP": ("exotic", "bearish"), "BARR_BOTTOM": ("exotic", "bullish"),
    "ABCD_BULLISH": ("harmonics", "bullish"),
    "ABCD_BEARISH": ("harmonics", "bearish"),
    "GARTLEY_BULLISH": ("harmonics", "bullish"),
    "GARTLEY_BEARISH": ("harmonics", "bearish"),
    "BAT_BULLISH": ("harmonics", "bullish"),
    "BAT_BEARISH": ("harmonics", "bearish"),
    "BUTTERFLY_BULLISH": ("harmonics", "bullish"),
    "BUTTERFLY_BEARISH": ("harmonics", "bearish"),
    "CRAB_BULLISH": ("harmonics", "bullish"),
    "CRAB_BEARISH": ("harmonics", "bearish"),
}


def catalog():
    # legacyChartPatV2: how this canonical type relates to the v2
    # chartPat payload still embedded in the panel snapshot (see
    # counting.LEGACY_TO_CANONICAL / docs/pattern-counting-contract.md).
    # None = no v2 counterpart (new in v3/v4). Imported lazily to
    # avoid a registry<->counting import cycle.
    from .counting import LEGACY_TO_CANONICAL
    legacy = {}
    for old, (canon, relation) in LEGACY_TO_CANONICAL.items():
        for c in canon:
            legacy[c] = {"legacyType": old, "relation": relation}
    return [{"pattern": k, "nameZh": _CHART_ZH.get(k, k),
             "direction": d, "family": f,
             "legacyChartPatV2": legacy.get(k)}
            for k, (f, d) in REGISTRY.items()]
