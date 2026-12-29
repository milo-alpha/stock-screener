"""Pattern family package (muse.chart_patterns.v4).

Split from the former single patterns.py with zero behaviour change for
existing detectors (parity-tested), then clean-room Phase A/B/C additions.
Uploaded reference scripts were NOT copied (license unknown); definitions
reimplemented from public textbook geometry. Contract: confirmed pivots
only, quality = geometric fit, RR descriptive, unknown never coerced.
"""
from .contract import (PATTERN_VERSION, MIN_BARS_PATTERN, MIN_BARS_BREAKOUT,
                       CHART_PATTERN_VERSION, quality_score, risk_reward,
                       status5_from, _mk, _CHART_ZH)
from .pivots import atr_wilder, confirmed_pivots
from .vcp import vcp_candidate, breakout_state
from .cup import cup_handle_candidate
from .channels_ranges import chart_levels
from .scan import evaluate_pattern, evaluate_chart_patterns
from .registry import REGISTRY, catalog, FAMILY_VERSION
from .counting import (COUNTING_CONTRACT_VERSION, LEGACY_CHARTPAT_VERSION,
                       LEGACY_CHARTPAT_V2_TYPES, LEGACY_TO_CANONICAL,
                       TYPE_ALIASES, PRIMARY_RULE, CANONICAL_PAT_STATES,
                       PAT_STATE_ALIASES, ACTIVE_PAT_STATES,
                       canonical_pat_state, canonical_type,
                       counting_spec, count_patterns)
from .dedupe import suppress_top_bottom, suppress_top_bottom_with_lineage

__all__ = ["PATTERN_VERSION", "MIN_BARS_PATTERN", "MIN_BARS_BREAKOUT",
           "CHART_PATTERN_VERSION", "FAMILY_VERSION", "REGISTRY", "catalog",
           "quality_score", "risk_reward", "status5_from", "atr_wilder",
           "confirmed_pivots", "vcp_candidate", "cup_handle_candidate",
           "breakout_state", "chart_levels", "evaluate_pattern",
           "evaluate_chart_patterns", "COUNTING_CONTRACT_VERSION",
           "LEGACY_CHARTPAT_VERSION", "LEGACY_CHARTPAT_V2_TYPES",
           "LEGACY_TO_CANONICAL", "TYPE_ALIASES", "PRIMARY_RULE",
           "CANONICAL_PAT_STATES", "PAT_STATE_ALIASES",
           "ACTIVE_PAT_STATES", "canonical_pat_state", "canonical_type",
           "counting_spec", "count_patterns", "suppress_top_bottom",
           "suppress_top_bottom_with_lineage"]
