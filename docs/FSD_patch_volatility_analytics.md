# FSD Patch — Data Confidence and Daily-Market Analytics (Sol, 2026-12-18)

Source: Perplexity GPT-6.2 Sol Thinking session 6ca9414c. Summary of spec; full text in thread.

## Scope
Adopt: Market Volatility Panel (VIX9D/VIX/VIX3M common-date), capability mode/health, four-state screening, provenance, confirmed swings, volume-profile proxy, folder hierarchy.
Exclude: options chain, pricer, IV rank/percentile, Postgres/multi-tenant.

## Key rules
- Common-date curve only, never mix newest-per-series; front/back slope descriptive only.
- CapabilityMode (supported/proxy/unsupported) separate from Health (available/degraded/stale/unavailable).
- Four-state pass/fail/unknown/not_applicable; unknown never fail; counts with denominator.
- Provenance as-of vs fetched-at distinct.
- Swings 2-left/2-right confirmed only, no BOS/CHoCH/provisional in this patch, no repaint.
- Volume profile proxy: 60 sessions, 24 bins, POC bin range, labelled estimated, insufficient coverage = no profile.
- Folder: contracts/engine/analytics/panel features, anti-over-fragmentation.

## Tasks (9)
1 contracts M, 2 source adapters/cache/rights L, 3 transactions/undo L, 4 four-state L, 5 import staging M, 6 volatility panel M, 7 swings M, 8 volume proxy M, 9 dependency/release S.
Acceptance AC-A..G, AC-UI, AC-R regression (shortcut union, Recent Changes undo, cap-12 import).
