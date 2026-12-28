# Pattern Stocktake vs Finviz (2026-12-18)
Ours chart (21): VCP, cup-handle, double top/bottom, H&S/inverse, asc/desc/sym triangle, bull/bear flag, channel, rectangle, high-tight flag, rising/falling wedge, broadening top/bottom, pipe top/bottom, island reversal top/bottom.
Finviz chart signals: Horizontal S/R (+Strong), TL Resistance/Support (+Strong), Wedge Up/Down, Triangle Asc/Desc, Wedge, Channel Up/Down/Channel, Double/Multiple Top/Bottom, H&S/inverse.
Gap ours missing: Horizontal S/R as named pattern (we have SR clusters internal), TL resistance/support as named, Multiple Top/Bottom (we double only), Strong variants, Channel Up/Down split (we channel generic), Wedge generic.
Ours extra vs Finviz: VCP, cup-handle, flags, rectangle, broadening, pipe, island, high-tight.
Candles ours 17 types; Finviz candlestick filter separate list.
Verification: not yet cross-checked vs Finviz per-stock labels; detectors descriptive unvalidated, prevalence high (258 confirmed, 46% extended). Need sample manual chart review + forward record 30-50.

## Update 2026-12-28 (engine side, muse.chart_patterns.v3 + muse.pattern_engine.v1)
Gaps closed: horizontal S/R + TL support/resistance named (strong = flag), multiple/triple top/bottom, channel up/down split, symmetric-triangle bullish/bearish context variants, inverse cup-handle, rounding bottom/top. Wedge generic = alias of rising/falling (no double-count detector). Asc/desc triangle verified already present. Every pattern now has status forming/just_breakout/confirmed/extended/expired, quality 0-100 (fit quality, not probability), trigger/invalidation/target, RR (unknown with reason when missing/extended/unreasonable). Daily/weekly/monthly aggregation from daily bars (incomplete final period excluded); 1H/4H unavailable_no_source (no scraping). Export outputs/pattern-scan.json + scan-row patternScan. Detail: docs/pattern-audit-rr.md. Still unvalidated; forward record 30-50 still outstanding.
