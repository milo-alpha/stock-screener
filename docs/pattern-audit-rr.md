# Pattern audit + completion + RR engine (2026-12-28, engine side only, no panel)

Versions: `muse.chart_patterns.v3`, `muse.pattern_engine.v1`
(`screener/patterns.py`, `screener/pattern_engine.py`).
Export: `outputs/pattern-scan.json`
(`python3 -m screener pattern-scan --offline`), plus per-row
`patternScan{best_active,best_rr,counts_by_timeframe,intraday}` in the
main scan and enriched `chartPat`/`pat` records. Descriptive geometry
only; detectors unvalidated; not advice.

## Audit checklist

### Specified, already built (kept)
- [x] FSD §7 VCP + cup-handle, confirmed pivots (no lookahead), breakout
  state machine, trend gate `similar_not_uptrend`, ATR/SR/trendline layer
  (`chart_levels`).
- [x] Chart patterns: double top/bottom, H&S/inverse, **ascending and
  descending triangle (verified present)**, symmetric triangle, bull/bear
  flag, channel, rectangle, high-tight flag, rising/falling wedge,
  broadening top/bottom, pipe top/bottom, island reversal top/bottom.
- [x] Candles (17 types, separate module, untouched).

### Specified / stocktake gaps, not built → now built
- [x] Horizontal S/R as named patterns (`HORIZONTAL_SUPPORT/RESISTANCE`,
  `strong` flag at ≥3 touches — Finviz Strong analogue as a flag, not a
  separate detector).
- [x] TL support/resistance as named patterns (`TL_SUPPORT/RESISTANCE`,
  `strong` flag).
- [x] Multiple top/bottom (≥4 extremes) and triple top/bottom (3);
  suppression multiple > triple > double, same side.
- [x] Channel up/down split (`CHANNEL_UP/DOWN`, flat stays `CHANNEL`;
  `CHANNEL` retained as alias).
- [x] Wedge generic: **no separate detector** — rising/falling wedge are
  the two converging same-slope cases; `WEDGE`/`WEDGE_UP`/`WEDGE_DOWN`
  are aliases to avoid double-counting identical geometry.
- [x] Symmetric triangle context variants
  (`SYMMETRIC_TRIANGLE_BULLISH/BEARISH`) only when the pre-pattern trend
  (30 bars into pattern start, known at start) is ≥±8%; otherwise generic
  neutral `SYMMETRIC_TRIANGLE`.
- [x] Inverse cup-handle (bearish cup), rounding bottom/top (saucer,
  quadratic fit, R²≥0.55).
- [x] Multi-timeframe daily/weekly/monthly (FSD Phase 3 MTF pattern scan
  part; MTF *confirmation badges* §8 still not built — see below).
- [x] Quality score, unified status, trigger/invalidation/target and RR
  on every pattern (previously: no quality, no RR, VCP/cup had no
  target, chart status was candidate/confirmed/invalidated + extended
  flag only, stale crossings were silently dropped).

### Built but not on UI/export (found in audit)
- `chart_levels` SR zones/trendlines were computed in scan only as candle
  key levels and exported only in optional chart payloads — **not in scan
  rows**. Now named HORIZONTAL/TL patterns are in `chartPat`,
  `patternScan` and `pattern-scan.json`. (Panel rendering is out of scope
  for this task; engine/export side only.)
- Secondary chart patterns were in scan JSON/counts but markdown showed
  primary only. Markdown now also carries multi-timeframe counts;
  full per-pattern detail is in `pattern-scan.json`.
- Finviz draft (`docs/finviz_pattern_draft.md`) signal scraping: **not
  built, deliberately** — FSD §0/§10: Finviz is external link + manual
  comparison only, no scraping. Own detectors are the implementation.

### Still not built / unavailable (labelled, not fabricated)
- Intraday 1H/4H: `unavailable_no_source` in every export. No intraday
  source connected; nothing scraped.
- FSD §8 MTF confirmation badges (1W trend → 1D pivot → 1H/4H trigger)
  and Phase 4 intraday trigger/visual review: not built.
- Forward validation of detectors (30–50 samples) still outstanding;
  prevalence remains high and overlapping (see counts).

## Detector semantics

- Lookahead-free: confirmed pivots only (pivot at bar i known at i+3
  daily, i+2 weekly/monthly); breakout crossings evaluated only after
  pivot confirmation; rounding fit uses bars up to the last bar and does
  not back-date a breakout; symmetric-triangle context uses only
  pre-pattern bars.
- Status (`status5`): `forming` (trigger not crossed),
  `just_breakout` (first close beyond trigger, crossing age ≤2 bars),
  `confirmed` (age 3–10, not extended), `extended` (>5% past trigger),
  `expired` (invalidated or crossing >10 bars ago — previously dropped
  silently, now counted). Legacy `status`/`raw_status` preserved.
  Level patterns (horizontal/TL) are level-holding: `forming` while the
  level holds, `expired` once closed through.
- Quality 0–100 = **geometric fit quality only** (50% symmetry/residual
  fit, 30% structure height/touches, 20% recency), never a win
  probability. `quality_basis` flags `partial_…` when a legacy detector
  supplies no fit error.
- Every pattern carries `trigger`, `invalidation`/`stop`, `target`
  (measured move; `null` when non-positive, wrong side, or >100% away),
  `dist_pct`, `breakout_age_bars`, `quality_score/components`, `rr`.

## RR

- Long: `(target-entry)/(entry-stop)`; short/bearish:
  `(entry-target)/(stop-entry)`.
- Entry = trigger while `forming`, last close once
  `just_breakout`/`confirmed`; level patterns use last close.
  Note: symmetric measured-move patterns (double/triple/H&S) therefore
  have RR = 1.0 by construction while forming — arithmetic, not a signal.
- RR `unknown` with reason when: target/stop/entry missing, direction
  undetermined (neutral forming: rectangle/channel/generic symmetric),
  status `extended`/`expired`, risk or reward non-positive, risk <0.25%
  or >25% of entry, reward >100% of entry, or RR >10
  (`unreasonable_levels`).
- Per stock: `best_active` = active (forming/just_breakout/confirmed)
  pattern with known RR ranked status → quality → RR; `best_rr` =
  maximum-RR active pattern, reported separately so "best" is not
  cherry-picked by tight stops.

## Timeframes

- Weekly = ISO week, monthly = calendar month, aggregated from daily
  OHLCV (open first, high max, low min, close last, volume sum).
- Final incomplete period bucket is **excluded** from detection
  (FSD §3.2 unfinished bars are display-only) and reported per row as
  `incomplete_period_excluded`. So weekly lags to the last completed
  week and monthly to the last completed month.
- Minimum bars 60/40/20 and pivot confirmation 3/2/2 bars for
  daily/weekly/monthly; long-window detectors (cup 30–180 bars,
  rounding) therefore rarely/never fire monthly — counts say so honestly.
- Trend gate (Minervini 1/5/6) applies to daily bullish breakout
  patterns only, not weekly/monthly and not level patterns.
- Counts are signal counts per pattern × timeframe × status; detectors
  overlap by design (e.g. horizontal S/R beside a rectangle).
