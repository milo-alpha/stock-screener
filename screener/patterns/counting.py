"""Frozen pattern counting contract (muse.pattern_counting.v1).

One vocabulary for every surface that counts patterns, so the legacy
chartPat payload (muse.chart_patterns.v2, 17 types, still embedded in
the panel scan snapshot) and the pattern-scan registry
(muse.chart_patterns.v4, 65 types) can be merged in stages without
silently changing what a number means. Full prose: 
docs/pattern-counting-contract.md. Rules frozen here:

* canonical type = a REGISTRY key. Aliases (WEDGE, CUP, ...) are
  display/filter synonyms only, never counted as their own type.
* source version travels with every count; counts from different
  source versions are never summed or compared without the catalog
  mapping below (identity / split / suppressed_by).
* unit is explicit: "signals" (overlapping detections; one stock may
  contribute many, across types and timeframes) or "stocks"
  (distinct symbols per type). Primary counts are stocks by
  construction (<=1 primary per stock per timeframe).
* primary rule is named, not re-derived per surface.
* threshold is explicit: min_quality=0 means no quality filter.
  A display default (e.g. panel grid quality>=60) is a filter on
  top of the contract count, never the contract count itself.
* visibility: "active" counts may be shown as the headline number;
  "shadow" counts are computed and labelled for comparison during a
  staged merge and must not replace the active number until cutover.
"""
from __future__ import annotations

from .contract import CHART_PATTERN_VERSION, PATTERN_VERSION
from .registry import REGISTRY

COUNTING_CONTRACT_VERSION = "muse.pattern_counting.v1"

LEGACY_CHARTPAT_VERSION = "muse.chart_patterns.v2"
# The 17 types present in the embedded v2 chartPat payload
# (panel scan snapshot asOf 2026-12-21; verified by enumeration).
LEGACY_CHARTPAT_V2_TYPES = (
    "DOUBLE_TOP", "DOUBLE_BOTTOM", "HEAD_SHOULDERS",
    "INVERSE_HEAD_SHOULDERS", "ASCENDING_TRIANGLE",
    "DESCENDING_TRIANGLE", "SYMMETRIC_TRIANGLE", "BULL_FLAG",
    "BEAR_FLAG", "CHANNEL", "RECTANGLE", "RISING_WEDGE",
    "FALLING_WEDGE", "BROADENING_TOP", "BROADENING_BOTTOM",
    "PIPE_TOP", "PIPE_BOTTOM",
)

# legacy v2 type -> (canonical v4 types, relation)
# identity: same detector key. split: v2 umbrella key was narrowed in
# v4, so the v2 count equals the sum of the listed v4 counts (same
# asOf, daily). suppressed_by: same key, but v4 precedence removes
# the signal when a stronger same-side type fires (see dedupe.py),
# so the v4 count is strictly the post-suppression remainder.
LEGACY_TO_CANONICAL = {
    t: ((t,), "identity") for t in LEGACY_CHARTPAT_V2_TYPES
}
LEGACY_TO_CANONICAL.update({
    "CHANNEL": (("CHANNEL", "CHANNEL_UP", "CHANNEL_DOWN"), "split"),
    "SYMMETRIC_TRIANGLE": (
        ("SYMMETRIC_TRIANGLE", "SYMMETRIC_TRIANGLE_BULLISH",
         "SYMMETRIC_TRIANGLE_BEARISH"), "split"),
    "DOUBLE_TOP": (("DOUBLE_TOP",), "suppressed_by:TRIPLE_TOP,MULTIPLE_TOP"),
    "DOUBLE_BOTTOM": (
        ("DOUBLE_BOTTOM",), "suppressed_by:TRIPLE_BOTTOM,MULTIPLE_BOTTOM"),
})

# Display/filter synonyms -> canonical types. Never counted separately.
TYPE_ALIASES = {
    "WEDGE": ("RISING_WEDGE", "FALLING_WEDGE"),
    "WEDGE_UP": ("RISING_WEDGE",),
    "WEDGE_DOWN": ("FALLING_WEDGE",),
    "CUP": ("CUP_HANDLE",),
}

PRIMARY_RULE = (
    "chartpat_rank_v1: status rank confirmed<candidate<"
    "similar_not_uptrend<invalidated, status5=expired demoted below "
    "all active, then |dist_pct| ascending; primary is per stock per "
    "timeframe, secondary is the remainder in the same order"
)

# --- VCP/cup state vocabulary -------------------------------------------
# Root cause of the engine/panel split: breakout_state() has always
# emitted "confirmed" (volume-confirmed trigger), while the panel
# filter invented the key "confirmed_breakout" and defensively
# accepted both spellings in several places. "confirmed" is also a
# status5 value with a different meaning (crossing age 3-10 bars),
# which is why the panel reached for a distinct word. Resolution:
# the canonical pat.state vocabulary below is owned here, at the
# source; projections must emit these exact strings. Panel-side
# aliases are accepted on input only (canonical_pat_state) and must
# never be emitted by the engine.
CANONICAL_PAT_STATES = (
    "candidate", "weak_breakout", "confirmed", "extended", "expired",
    "invalidated", "similar_not_uptrend", "no_setup",
    "insufficient_data",
)
PAT_STATE_ALIASES = {
    "confirmed_breakout": "confirmed",
    "weak": "weak_breakout",
}
# States that count as an active VCP/cup candidate (vcpCandidates /
# cupHandleCandidates in the scan payload).
ACTIVE_PAT_STATES = ("candidate", "weak_breakout", "confirmed")


def canonical_pat_state(state):
    """Map any accepted spelling to the canonical pat.state.

    Unknown values pass through unchanged (never coerced), so a new
    engine state surfaces as itself instead of being silently folded
    into a known bucket."""
    return PAT_STATE_ALIASES.get(state, state)


def canonical_type(pattern):
    """Canonical registry key for a pattern name, or None for an
    alias/unknown (aliases expand via TYPE_ALIASES, not counted)."""
    return pattern if pattern in REGISTRY else None


def counting_spec(source_version=CHART_PATTERN_VERSION, unit="signals",
                  primary_only=False, min_quality=0, statuses=None,
                  visibility="shadow"):
    """The frozen spec echoed beside every count produced under it."""
    if unit not in ("signals", "stocks"):
        raise ValueError(f"unknown counting unit {unit!r}")
    if visibility not in ("active", "shadow"):
        raise ValueError(f"unknown visibility {visibility!r}")
    if primary_only and unit != "stocks":
        raise ValueError("primary counts are stocks by construction")
    return {
        "contract": COUNTING_CONTRACT_VERSION,
        "source_version": source_version,
        "unit": unit,
        "primary_only": bool(primary_only),
        "primary_rule": PRIMARY_RULE if primary_only else None,
        "min_quality": min_quality,
        "statuses": list(statuses) if statuses else None,
        "visibility": visibility,
    }


def count_patterns(rows, spec=None):
    """Count per canonical type under a counting_spec.

    rows: iterable of per-stock dicts {symbol, signals:[{pattern,
    status/status5, quality_score/quality, primary?}]}. Signals with
    a non-canonical pattern (alias/unknown) are reported under
    "unmapped", never folded into a canonical bucket. Quality
    threshold: a signal with unknown quality fails a positive
    threshold (unknown never coerced to a pass)."""
    spec = spec or counting_spec()
    counts, unmapped, denominator = {}, {}, 0
    for row in rows:
        denominator += 1
        seen = set()
        for sig in row.get("signals") or []:
            if spec["primary_only"] and not sig.get("primary"):
                continue
            status = sig.get("status5") or sig.get("status")
            if spec["statuses"] and status not in spec["statuses"]:
                continue
            if spec["min_quality"]:
                q = sig.get("quality_score", sig.get("quality"))
                if q is None or q < spec["min_quality"]:
                    continue
            pat = sig.get("pattern")
            if canonical_type(pat) is None:
                unmapped[pat] = unmapped.get(pat, 0) + 1
                continue
            if spec["unit"] == "stocks":
                if pat in seen:
                    continue
                seen.add(pat)
            counts[pat] = counts.get(pat, 0) + 1
    return {"spec": spec, "denominator_stocks": denominator,
            "counts": dict(sorted(counts.items())),
            "unmapped": dict(sorted(unmapped.items(),
                                     key=lambda kv: str(kv[0])))}


__all__ = [
    "COUNTING_CONTRACT_VERSION", "LEGACY_CHARTPAT_VERSION",
    "LEGACY_CHARTPAT_V2_TYPES", "LEGACY_TO_CANONICAL", "TYPE_ALIASES",
    "PRIMARY_RULE", "CANONICAL_PAT_STATES", "PAT_STATE_ALIASES",
    "ACTIVE_PAT_STATES", "canonical_pat_state", "canonical_type",
    "counting_spec", "count_patterns", "PATTERN_VERSION",
]
