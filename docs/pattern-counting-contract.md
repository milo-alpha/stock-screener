# Pattern counting contract — muse.pattern_counting.v1 (frozen)

Staged merge of the legacy `chartPat` surface into the pattern-scan
registry, proper: no surface re-derives what a count means, and no
number changes silently at cutover. Code: `screener/patterns/counting.py`
(+ lineage in `dedupe.py`, catalog annotation in `registry.py`,
source canonicalisation in `scan.py`). Panel consumption is a separate
worker; this document is the contract it consumes.

## The frozen fields

Every pattern count, on every surface, is identified by all of:

| field | frozen meaning |
|---|---|
| canonical type | a `REGISTRY` key (65 types, `muse.chart_patterns.v4`). Aliases (`WEDGE`→rising/falling, `WEDGE_UP/DOWN`, `CUP`→`CUP_HANDLE`) are display/filter synonyms, never counted as their own type/tile. |
| source version | travels with the count (`muse.chart_patterns.v2` legacy chartPat, `muse.chart_patterns.v4` registry, `muse.patterns.v1` VCP/cup). Counts from different source versions are never summed, and never compared except through the catalog mapping below. |
| unit | `signals` = overlapping detections (one stock contributes many, across types/timeframes); `stocks` = distinct symbols per type. The denominator (stocks scanned, aligned only) travels with the count. |
| primary rule | `chartpat_rank_v1`: status rank confirmed < candidate < similar_not_uptrend < invalidated, `status5=expired` demoted below all active, then \|dist_pct\| ascending. Primary is per stock per timeframe, so primary counts are `stocks` by construction (≤1/stock/timeframe); secondary is the remainder in the same order. `best_active` (status5→quality→RR, known-RR only) is a different selection and must not be labelled "primary". |
| threshold | explicit `min_quality`; `0` = no quality filter, and that is the contract count. A display default (panel grid quality ≥60) is a labelled filter on top, never the contract count. Unknown quality fails a positive threshold (never coerced). Detector-internal gates (candidate ≤12% from trigger, crossing >10 bars = expired) are part of the source version, not the threshold. |
| visibility | `active` = may be shown as the headline number. `shadow` = computed and labelled for comparison during the staged merge; must not replace the active number until cutover criteria below are met. |

Worked units on the embedded snapshot (asOf 2026-12-21, 518 stocks):
legacy chartPat = 826 signals, 431 stocks with a primary. Pattern-scan
daily = 2,584 signals at `min_quality=0`; 2,427 at quality ≥60 — the
157 difference is a filter, and any surface showing 2,427 must say so.

## Catalog mapping: chartPat v2 (17 types) → v4 registry (65)

17 v2 types map onto 21 canonical types; the other 44 registry types
have no v2 counterpart (new in v3/v4, honest zero in v2 terms).
`catalog()` carries this per type as `legacyChartPatV2`. Daily counts
below are the embedded snapshot (same asOf both sides).

| v2 type | relation | canonical v4 | v2 signals | v4 daily signals |
|---|---|---|---|---|
| DOUBLE_TOP | suppressed_by TRIPLE/MULTIPLE_TOP | DOUBLE_TOP | 173 | 86 |
| DOUBLE_BOTTOM | suppressed_by TRIPLE/MULTIPLE_BOTTOM | DOUBLE_BOTTOM | 125 | 69 |
| CHANNEL | split (umbrella narrowed to flat) | CHANNEL + CHANNEL_UP + CHANNEL_DOWN | 59 | 3 + 21 + 37 = 61 |
| SYMMETRIC_TRIANGLE | split (context variants) | SYMMETRIC_TRIANGLE + _BULLISH + _BEARISH | 39 | 17 + 10 + 12 = 39 |
| HEAD_SHOULDERS | identity | HEAD_SHOULDERS | 14 | 16 |
| INVERSE_HEAD_SHOULDERS | identity | INVERSE_HEAD_SHOULDERS | 41 | 43 |
| RISING_WEDGE | identity | RISING_WEDGE | 29 | 30 |
| 10 remaining (DOUBLE_* excluded above; ASC/DESC_TRIANGLE, BULL/BEAR_FLAG, RECTANGLE, FALLING_WEDGE, BROADENING_TOP/BOTTOM, PIPE_TOP/BOTTOM) | identity | same key | — | byte-identical counts |

Identity is a key mapping, not a count guarantee: small deltas
(H&S +2, inverse H&S +2, rising wedge +1, channel split +2) come from
detector changes between v2 and v4 and must be shown as version
deltas, not absorbed. The symmetric-triangle split sums exactly.

## Double-top/bottom suppression lineage (embedded data)

The headline drop is fully attributable, per stock, to the v4
precedence rule `multiple > triple > double` (same side) in
`dedupe.suppress_top_bottom_with_lineage`:

- DOUBLE_TOP 173 → 86: 88 v2 stocks lost, **all 88** carry a
  same-side suppressor in v4 daily (53 TRIPLE_TOP, 35 MULTIPLE_TOP;
  disjoint because multiple also suppresses triple), **0 unexplained**.
  1 gained (LVS, `status5=expired` — retained in v4, absent in v2).
- DOUBLE_BOTTOM 125 → 69: 59 lost, **all 59** suppressed
  (28 TRIPLE_BOTTOM, 31 MULTIPLE_BOTTOM), **0 unexplained**.
  3 gained (HONA, RTX, TKO; all `status5=expired`).

So the v4 double count is the post-suppression remainder, and
double+triple+multiple must never be summed into a "tops" total
without stating that precedence already removed the overlaps.
Going forward `evaluate_chart_patterns` returns `suppressed[]`
(`pattern`, `suppressed_by`, `rule`, `status`, `status5`) so lineage
is in the data, not reconstructed by diffing snapshots.

## VCP state vocabulary — root cause and canonicalisation

Engine `breakout_state()` has always emitted `confirmed`
(volume-confirmed trigger; `muse.patterns.v1`). The panel filter
invented the key `confirmed_breakout` — plausibly to avoid colliding
with `status5=confirmed`, which means something else (crossing age
3–10 bars) — and then defensively accepted both spellings in the
filter, badge, active-list and overview count. Two spellings for one
state, owned by neither side.

Canonicalisation is at the source/projection boundary, in the engine:
`counting.CANONICAL_PAT_STATES` is the vocabulary
(`candidate, weak_breakout, confirmed, extended, expired,
invalidated, similar_not_uptrend, no_setup, insufficient_data`);
`evaluate_pattern` emits `state` through `canonical_pat_state()`, so
the engine never emits `confirmed_breakout` (or `weak`).
`PAT_STATE_ALIASES` accepts those spellings on input only, for
legacy saved filters; unknown states pass through uncoerced.
Active-candidate counting (`vcpCandidates`/`cupHandleCandidates`)
is frozen as pattern match + state ∈ `ACTIVE_PAT_STATES`
(candidate/weak_breakout/confirmed) — note this excludes
`similar_not_uptrend`, which is why 12 daily VCP detections in the
pattern scan correspond to `vcpCandidates=5` in the scan payload.
Panel-side removal of the dual-spelling acceptance is the panel
worker's cutover step, against this vocabulary.

## Staged merge

1. **Shadow (now):** legacy chartPat counts stay `active` where they
   are displayed today; contract counts (`counting_spec`,
   `count_patterns`, `suppressed[]`, catalog `legacyChartPatV2`)
   are `shadow` — computed, labelled with source version/unit/
   threshold, compared, not headlined. `evaluate_chart_patterns`
   echoes its spec with `visibility="shadow"`.
2. **Cutover criteria:** panel reads canonical type/state only (no
   `confirmed_breakout` emission or dual acceptance), every displayed
   count carries unit + source version + threshold label, and the
   v2→v4 deltas above are shown as version deltas at first display.
3. **After cutover:** chartPat v2 counts retire; the mapping table
   stays as lineage. Detectors remain descriptive/unvalidated;
   forward-record 30–50 sample gate unchanged. 1H/4H remain
   unavailable, not fabricated.
