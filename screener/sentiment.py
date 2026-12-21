"""Thin facade: fetch (primary CNN) vs replica (fallback) split 2026-12-16.

New code should import screener.sentiment_fetch / sentiment_replica
directly; this module re-exports for compatibility."""
from .sentiment_fetch import *  # noqa: F401,F403
from .sentiment_fetch import (  # noqa: F401
    CNN_URL, CACHE, CNN_COMPONENT_KEYS, FRED_CACHE, FRED_SERIES,
    FRED_ALL_SERIES, FRED_CSV_URL, FRED_INPUT_START, BUNDLES_DIR,
    fetch_fear_greed, fetch_fred_oas, fetch_sentiment_inputs,
    create_input_bundle, parse_cnn, parse_fred_series_csv,
    _parse_fred_csv, _cnn_out, _session)
from .sentiment_replica import (  # noqa: F401
    SENTIMENT_VERSION, SENTIMENT_VERSION_V3, SENTIMENT_VERSION_V4,
    breadth, muse_proxy, muse_proxy_v2, muse_proxy_v3, muse_proxy_v4,
    select_primary, _rolling_extreme, _z_score, _pct_rank,
    _logistic_score, _raw_series, _mirror_proxy)
