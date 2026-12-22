# Ownership profile Phase 0–2 + mandate proxy (2026-12-22)

Consensus: Sol / Neon / Sonnet exchange (Karlos directed Neon
scripting; implementation adapted to this codebase). Separate,
dated evidence blocks — no composite score, no gate, no ranking.
CAN SLIM I v1 (`i.public_13f_broadening.v1`, enforced) is
byte-for-byte unchanged; ownership is diagnostic-only beside it.

## Blocks

- **Phase 0 concentration** — holder count, top-1/5/10 share of
  *reported* 13F common-long shares, HHI, effective holders
  (1/HHI), top-10 holders with names from the manager dimension
  (`manager_dimension`, extracted from archived bulk-ZIP
  `COVERPAGE.tsv` `FILINGMANAGER_NAME`; the DB previously stored
  manager CIK only).
- **Phase 1 QoQ changes** — comparable panel (managers effective
  in both quarters): new / adding / trimming / exiting /
  unchanged, 5% deadband, share magnitudes, net delta, and a
  conflict flag when both sides are ≥35% of active changers
  (≥10 changers). Reported-holding changes, not trades.
- **Phase 2 XBRL denominator** — shares outstanding from SEC
  XBRL companyconcept (`us-gaap CommonStockSharesOutstanding`,
  then `dei EntityCommonStockSharesOutstanding`), exact
  period-end first, else preceding ≤7 days labelled approximate;
  facts filed after the cutoff are invisible; no later
  cover-page/EPS-share fallback. Institutional % = reported 13F
  shares / denominator; >100% is flagged, never clamped.
  Multi-class issuers (several listed classes in the universe)
  are unknown — the XBRL total is not class-specific.
- **Mandate proxy** — `known_passive` / `known_active` /
  `known_mixed` / `mandate_unknown`, sourced only from N-PORT
  mandate evidence: coverage ≥0.80 of the manager's 13F book,
  evidence period end within 180 days before the 13F period,
  filed ≤ cutoff; passive AUM share ≥0.90 / ≤0.10 / between.
  No evidence = `mandate_unknown`, never guessed. There is no
  curated seed registry and no inferred active/passive label.
- **Broad-book badge** — >1,500 distinct CUSIPs in the reported
  book. A factual badge only, **never passive** (broad quants
  and mixed complexes file broad books too). Narrow-book
  (≤250 CUSIPs) is likewise a signature only, never active.
- **Double-count guard** — N-PORT contributes mandate labels
  only; every share sum is 13F holdings only, and
  passive+mixed+active+unknown shares reconcile exactly to the
  reported total (asserted at materialization). Institutional
  (13F) and mutual-fund (N-PORT) lenses overlap and are
  non-additive: never add or subtract them.

## Pipeline

```
python3 -m screener ownership-dimension      # COVERPAGE -> manager_dimension
python3 -m screener ownership-xbrl-fetch     # XBRL shares outstanding (cached)
python3 -m screener ownership-materialize    # offline pinned run (518)
python3 -m screener ownership-read AAPL      # pinned read, no holdings scan
python3 -m screener ownership-export         # outputs/ownership-profile.json
python3 -m screener ownership-nport-ingest <json>   # mandate evidence
```

API: `GET /v1/securities/{ticker}/details?include=ownership`
serves the pinned run only. Panel detail shows the diagnostic
blocks (concentration, cohort flow, institutional %, mandate
composition, broad-book badge) labelled display-only.

## Honest limits

- No N-PORT mandate evidence is ingested yet, so mandate
  composition is currently `mandate_unknown` — by design, not a
  bug. Ingesting evidence (fund-series → manager mapping with
  coverage) is the next data step; until then no passive/active
  claim is made anywhere.
- 13F is quarter-end, ~45-day-lagged, long-only, >$100M-AUM
  managers only: no insider, retail, short, or intra-quarter
  ownership. Reported share sums can be outlier-polluted
  (>100% flags surface this).
- Securities without a CUSIP mapping (e.g. ANT/MDLN/VYLR in the
  2026-12-21 universe) are unknown, never coerced.
- Retention: bulk ZIPs (~100MB/quarter) are the source of
  truth; the manager dimension + materialized runs are small.
  Parsed raw rows remain the trim candidate, not the ZIPs.

## P1–P6 (2026-12-23, Karlos: implement all, Neon scripting)

- **P1 N-PORT** — SEC bulk ZIPs streamed, universe CUSIPs only,
  per-series aggregate + series dimension. Index bucket only on
  explicit "index" in series name (labelled evidence tier);
  rest `unclassified`, never assumed active. Fund lens is
  non-additive with 13F. Mandate registry table requires
  source+date per entry; manager mandate evidence still
  fail-closed without coverage-mapped evidence.
- **P2 denominator** — strict exact/≤7d field unchanged;
  separate labelled `approx_preceding_8_30d` tier +
  `institutionalPctApprox`, blocked by intervening >5% shares
  change. 31–90d remains unknown (audit only).
- **P3 conflict v2** — reason-coded material-conflict finding;
  legacy flag retained for comparison. Starting thresholds,
  blinded precision/recall audit not yet run.
- **P4 insider** — SEC form345 bulk ingest (universe issuers),
  cluster shadow ≥3 officers/directors priced P/30d with
  14/30/60 grid; DEF 14A pilot group-row extraction, typed
  unknown on ambiguity, staleness labelled.
- **P5 retention** — inventory + trim (dry-run default): parsed
  raw only beyond 8 hot quarters with aggregate present;
  ZIPs/dimension/aggregates permanent; download copies removed
  only when content-archived.
- **P6 4Q trend** — holder-count direction score [-3,3] + raw
  counts over last 4 quarter-ends; missing quarter = unknown.
  Backfill windows Dec25–Feb26 + Mar–May26 ingested for
  2025-12-31 / 2026-03-31 periods.

All diagnostic-only; I v1 byte-unchanged, never gated/ranked.

## R1–R8 (2026-12-23)

See `docs/ownership-r1-r8.md`: baseline manifest, series→manager
crosswalk (evidence still 0, mandate unknown), conflict audit
frame/sample, DEF 14A full-universe dispositions (321/179/18),
ZIP archive trim (923MB), materialize agg cache (8m38s→27s),
hosting design doc (no deploy), 13D/G pilot (515 issuers),
I v2 preregistration (no enforcement).
