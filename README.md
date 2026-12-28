# Muse Stock Screener — Phase 1

US daily vertical slice per FSD v3.3.2 (`docs/FSD_v3.3.md`).
Universe: S&P 500 ∪ NASDAQ-100 ∪ Dow Jones Industrial Average union, deduped by
symbol, each row tagged `indices` [SPX/NDX/DJI] (SPX signed off by Karlos
2026-12-15; NDX+DJI added 2026-12-17, phase3a). Muse RS pool is the union —
RS ratings are not directly comparable with pre-phase3a S&P-500-only snapshots.

## Run

```bash
cd stock-screener   # repo root (locally ~/workspace/stock-screener)
python3 -m unittest discover -s tests -v   # fixture-driven, offline (261 tests at 2026-12-29, count grows)
python3 -m screener scan                   # full union universe, writes report + JSON
python3 -m screener scan --limit 20        # quick subset (RS will not publish: gate >=100)
python3 -m screener scan --offline         # cache only, no network
```

Reports land in `outputs/phase1_scan_<asOf>.{md,json}`.
All fetched data is cached under `data/` (constituents snapshot, per-symbol bars,
per-symbol EDGAR facts, SEC ticker→CIK map), so reruns are offline-capable.
Delete a cache file to force refetch of that item.

## What it computes

- **Muse RS Rating** (pool-relative 1–99, not official IBD): 4×63d returns weighted
  40/20/20/20 over 253 closes; U/T/R denominator sets; publishes only if
  |R|≥100 and |R|/|T|≥80%. Liquidity gate: 20d avg dollar volume ≥ USD 10M
  (provisional, pending Karlos sign-off).
- **Minervini trend template**: 8 items, per-item data windows (§16.7), three-state.
- **CAN SLIM-style**: C/A from EDGAR GAAP diluted EPS, N = 252d new high
  (catalyst source unverified → unknown otherwise), S = `base_high`
  (B(t) && !B(t−1), volume ≥1.4× prior-50 mean), L = RS≥80,
  I = `i.public_13f_broadening.v1` shadow (2026-12-22; unknown/non-blocking
  until promoted, best label 「可評估項全通過；I 待補」),
  M = SPX close>SMA50>SMA200 local proxy.
- Aggregation removes `not_applicable`, never `unknown`;
  `phaseEvaluableCompleteCount` counts six enabled CAN SLIM items conclusive.
- `evidenceCutoffAt` frozen at scan start; EDGAR facts selected by
  latest `filed` ≤ cutoff, same-timestamp conflicts → unknown, no Q4 subtraction.
- `seriesSnapshotId` = hash of constituents date + symbols + bar endpoints + rule versions.

## Data provenance

| Data | Source | Basis |
|---|---|---|
| Constituents | Wikipedia constituent-list pages for SPX/NDX/DJI, snapshots cached with retrieval date (`data/constituents_<INDEX>_<date>.json`); NDX ICB sector labels normalised to GICS | Current list at retrieval; **not** point-in-time history |
| Daily bars | Yahoo Finance chart API, range=2y | `close` split-adjusted, dividend **not** adjusted (FSD §3.2 provisional); volume as reported |
| EPS | SEC EDGAR companyconcept `EarningsPerShareDiluted` (USD/shares), ticker→CIK via `company_tickers.json` | GAAP diluted; single-quarter as disclosed only |

Rate limits: Yahoo bars through a bars-specific gate (0.25s spacing,
4 workers, durable 429 cooldown; env-tunable, kill switch
`SCREENER_YAHOO_BARS_DISABLED=1`); EDGAR sequential with 0.12s sleep
and a declared User-Agent, well under SEC fair-access limits.

## Known limits

- I (institutional sponsorship) is shadow v1 → unknown/non-blocking
  until promotion gates pass (see below);
  CAN SLIM can never show 「完整通過」 in Phase 1.
- C/A use GAAP diluted EPS, not the adjusted EPS IBD typically uses;
  companies that don't report the concept (or report only annually) → unknown.
- Constituents snapshot is today's list; historical replay would carry
  survivorship bias. `asOf` is the last completed US session in the data.
- Yahoo is an unofficial free endpoint: no SLA, no redistribution rights;
  Futu MCP remains the intended primary source once access is verified.
- S is a 50-day closing-high proxy, not a base/pattern breakout.
- EDGAR `filed` is date-granular; cutoff comparison is by calendar date.

## Phase 2 patterns (2026-12-15)
`screener/patterns.py` (muse.patterns.v1): Wilder ATR, confirmed pivots,
VCP/cup-handle candidates, breakout state machine, SR/trendline levels.
Scan rows gain `pat{}`; counts gain vcp/cup/confirmed/weak/insufficient.
Chart payloads (pattern-active + Minervini 8/8) exported to
`outputs/charts/<SYMBOL>.json` (120 bars).
Run: `python3 -m screener scan --offline --suffix _phase2`

## Pattern completion + RR engine (2026-12-28, engine side only)
`muse.chart_patterns.v3` + `muse.pattern_engine.v1`: triple/multiple
top/bottom, inverse cup-handle, rounding bottom/top, named horizontal
S/R + TL support/resistance (strong = flag), channel up/down split,
symmetric-triangle context variants (generic wedge = alias). Every
pattern: status forming/just_breakout/confirmed/extended/expired,
quality 0-100 (geometric fit, not probability), trigger/invalidation/
target, RR long/short with unknown reasons. Daily/weekly/monthly from
daily bars (incomplete final period excluded); 1H/4H
unavailable_no_source. Run:
`python3 -m screener pattern-scan --offline` -> `outputs/pattern-scan.json`;
scan rows gain `patternScan{best_active,best_rr,counts_by_timeframe}`.
Audit + definitions: `docs/pattern-audit-rr.md`. Descriptive, unvalidated.

VCP gates (Neon decision A + polish, 2026-12-15): `min_first_depth=0.03`
(first contraction ≥3%, **provisional pending forward validation over
30 events** — rejects pivot-noise micro-contractions such as PTC
1.03%→0.53%), `min_high_retention=0.85` (last high ≥85% of first high),
`max_last_low_age=25` bars. Contractions remain fractions (4dp).

## Phase 2c completion (2026-12-15)
- Sentiment: real CNN Fear & Greed via production.dataviz.cnn.io (cached
  data/fear_greed.json, history90) + pool breadth (%>SMA50/200, A/D, 52w
  highs/lows) + Muse 情緒代理 cross-check (labelled non-CNN, formula in export).
- Rankings: top10 RS / Minervini nearest pivot / volume ratio; sector median RS.
- S modes per row `sModes{base_high,pattern,recent_breakout}` (§6.1; CAN SLIM
  S still defaults base_high). recent_breakout = confirmed within 5 trading
  days incl. confirmed day, close>=pivot, confirm vol>=1.4.
- Pattern events persisted data/events.json (idempotent upsert), paper
  return_5d/10d/20d null until future bars exist.
- volumeRatio50 on all rows; chart payloads for all 503 (rounded/compact).
- N: EDGAR 8-K 30d catalyst proxy flag (verified filing, not catalyst proof;
  does not pass N alone). I: 13F proxy blocked — no per-issuer holder-count
  API in EDGAR; needs bulk 13F aggregation. Kept unknown, not faked.

## Sentiment proxy v2 — CNN mirror (2026-12-16, Karlos chose mirror)
- `muse.sentiment.v2`: 7 equal-weight components mirroring CNN methodology
  (momentum SPX/SMA125 dev, strength net 52w H/L, breadth McClellan-style
  volume oscillator, put/call, VIX/SMA50 dev, junk HYG/IEF 20d rel,
  safe haven SPX-TLT 20d). Each raw -> trailing-252d z -> clip(50+20z).
  K=20 calibrated on 90d composite MAE vs CNN (in-sample, disclosed).
- 鏡像 CNN 方法，非 CNN 官方；換算公式未公開，唔會完全吻合。
- CNN payload components + raw history retained in data/fear_greed.json.
  Put/call raw ratio taken from CNN payload: CBOE CDN 403, Yahoo ^CPC/^CPCE
  no symbol, Stooq JS-gated (checked 2026-12-16). Transform is ours.
- Old 4-component proxy kept as `museProxyLegacy`.
- Validation 2026-12-14: v2 13.97 vs CNN 22.09 (CNN @12-15, ours @12-14);
  90d corr 0.849, MAE 7.35, bias +4.44.

## Sentiment proxy v3 — Neon fixes (2026-12-16)
- `muse.sentiment.v3` (now `museProxy`): 7 equal-weight components, each
  rolling-252d percentile rank (mid-rank ties, min 60 obs) replacing
  clip(50+20z); inverted for put/call, VIX/SMA50 dev, junk spread.
  Publish gate >=5/7 components. v2 retained as `museProxyV2Legacy`,
  old 4-component as `museProxyLegacy`.
- Breadth raw = McClellan Volume Summation Index: cumsum(EMA19-EMA39 of
  RANA*1000) from pool adv/dec volume (raw corr vs CNN breadth raw
  0.21 -> 0.899). Junk raw = FRED HY-IG OAS spread
  (BAMLH0A0HYM2-BAMLC0A0CM, fredgraph.csv, cached data/fred_oas.json);
  FRED host timed out from this sandbox 2026-12-16 (urllib+curl, also
  downloaddata path; DBnomics does not mirror ICE series), so phase2f
  used labelled HYG/IEF fallback. Fetch code retained; cache will
  populate where FRED is reachable.
- Validation phase2f (ours @2026-12-14 vs CNN 22.09 @12-15): v3 4.91,
  point gap -17.2 (WIDER than v2 13.97 / -8.1 — percentile transform
  saturates near 0 in extreme selloff: breadth 0.2 vs CNN 43.8,
  strength 4.8 vs 34.4, VIX 18.1 vs 50). But 90d tracking improved:
  corr 0.849->0.887, MAE 7.35->6.96, bias +4.44->-4.05. Honest read:
  v3 tracks CNN better over time, overshoots fear at extremes; CNN
  transform is not a 252d percentile of its own raw levels.

## Hybrid sentiment fetch bundle (2026-12-16, Karlos approved)
- Online scan first builds an immutable input bundle
  `data/bundles/<UTC timestamp>/`: raw `cnn_snapshot.json`,
  `cnn_current.csv`, `cnn_history_long.csv`, `cnn_daily_long.csv`
  (midnight-labelled US session dates, dedupe keep-last, composite
  validated), per-series FRED CSVs (SP500, VIXCLS, BAMLH0A0HYM2,
  BAMLC0A0CM), ETF closes SPY/IEF/HYG/TLT via existing Yahoo fetcher
  (no yfinance), `market_inputs.csv`, `manifest.json` (sources,
  retrieved times, counts, non-fatal errors). Built in temp dir and
  renamed on success; existing bundles never overwritten.
- requests Session + Retry(3, backoff, 429/5xx). CNN keeps full
  browser UA (generic UA = 418). FRED fetched per-series with
  requests' default headers — FRED hangs on our browser UA but
  answers ~10s/series without it (verified 2026-12-16); series fetched
  in parallel. This fixed the phase2f FRED timeout: junk bond now uses
  real FRED HY-IG OAS spread (783 points in first live bundle).
- Bundle failure never breaks a scan: falls back to
  `data/fear_greed.json` / `data/fred_oas.json` caches with the error
  recorded (`sentiment.inputBundle`). Caches refreshed from each
  successful bundle. CLI: `python3 -m screener fetch-bundle`.
- Live proof 2026-12-16: bundle 20261216T141443Z, CNN 23.66 extreme
  fear, FRED spread 783 points, zero errors. phase2g rescan wired
  through bundle 20261216T141534Z; v3 4.91 (junk percentile unchanged
  at 0.2, source now FRED spread), validation90d corr 0.900 MAE 8.08
  (CNN history refreshed). Sentiment computation unchanged.

## Sentiment architecture split (2026-12-16, Karlos)
- `screener/sentiment_fetch.py` — FETCH only: CNN Fear & Greed (primary
  default) + FRED + immutable bundle. No index computation.
- `screener/sentiment_replica.py` — REPLICA only: own 7-component
  computation, fallback/on-request. v4 = v3 raws + logistic slope=1.0
  transform + silent-factor guard; v2/v3/legacy retained.
- `screener/sentiment.py` — thin facade re-exporting both (compat).
- Scan export: `sentiment.primary` = CNN when available, else replica
  with `cnnUnavailable=true` + reason; `sentiment.replica` always
  computed, labelled fallback/on-request.

## Phase 0-1 Yahoo containment (2026-12-21, Sol plan + Neon scripts)
Hybrid architecture: Python owns data acquisition, UI owns delivery.
This slice contains Yahoo holders (optional enrichment, fallback only —
SEC 13F is primary; holders never feed a screener rule):
- `screener/storage/` — SQLite (WAL, `data/screener.db`) job queue with
  partial-unique-index single-flight + fenced 60s leases, per-provider
  gate (1 in flight, 1 req/5s spacing, durable 429 cooldown honouring
  Retry-After as a floor, 10min doubling to 6h cap, half-open probe),
  last-good vendor cache (holders 7d soft / 30d hard TTL,
  confirmed_empty 24h, unsupported 7d; errors never overwrite last-good).
- `screener/providers/yahoo_holders.py` — read-and-admit (read path never
  calls Yahoo; stale serves last-good + admits one refresh job) and the
  gated worker (only place Yahoo is contacted; transport injected).
  Kill switch: `SCREENER_YAHOO_DISABLED=1`.
- CLI: `python3 -m screener holders AAPL MSFT` (envelopes, no fetch),
  `python3 -m screener holders-worker [--once]` (drain due jobs).
- Adaptive deviations from Neon scripts: unittest not pytest (repo
  convention), embedded migrations not .sql files (no migration runner),
  flat packages matching existing layout. Default urllib transport
  mirrors the panel crumb flow but is not yet live-verified from engine.
- Tests: `tests/test_phase01_yahoo.py` (17) — 100 cold opens -> 1 job/1
  transport call, zero transport calls during cooldown, fencing, TTLs.
Next phases (Sol): 2 stable IDs/envelopes/atomic releases, 3 CNN polling
into Python, 4 EDGAR archive, 5 fundamentals, 6 pinned features, 7 cutover.

## Phase 2-3 stable IDs / atomic releases / CNN polling (2026-12-21)
- `screener/storage/securities.py` — stable `SEC000001` IDs, never reused.
  Ticker is a label not identity; CIK is issuer-level (GOOG/GOOGL share
  one), so matching is FIGI > CUSIP > ticker, with ticker-reuse guard
  (CIK changed -> new security) and unambiguous same-CIK rename keeping
  its ID. Conflicting strong IDs raise and roll the sync back.
  CLI: `python3 -m screener securities-sync` (cached universe; 518 synced).
- `screener/storage/envelopes.py` — `muse.envelope.v1`: status
  fresh|stale|pending|unavailable|not_applicable (distinct from rule
  pass/fail), observedAt separate from fetchedAt, coverage, releaseId.
- `screener/storage/releases.py` — immutable `data/releases/<id>/`
  {manifest,payload}.json; validate (unique symbol/securityId, asOf,
  >=98% valid-close coverage gate) -> temp dir -> atomic rename ->
  single DB pointer swap. Failure leaves pointer/last-good untouched.
  Rollback re-verifies content hash, toggles via previous pointer.
  Retention newest 5, current never pruned. CLI: `releases`,
  `release-rollback [id]`, `scan --publish-release` (attaches
  securityIds, publishes scan atomically; off by default).
- `screener/providers/cnn_fear_greed.py` — CNN polling owned by Python:
  read serves last-good envelope, never fetches inline; worker is the
  only CNN contact, via ProviderGate (1 in flight, 30s spacing, durable
  429 cooldown honouring Retry-After), one request no retries (old
  Retry(429) session would amplify against the gate). Cadence regular
  ET hours (holidays not modelled): open 5min, weekday off 30min,
  weekend 6h; hard TTL 24h. Unchanged observation does not reset
  freshness; schema drift/errors keep last-good. Kill switch
  `SCREENER_CNN_DISABLED=1`. CLI: `fear-greed`, `fear-greed-worker`.
  Live-verified 2026-12-21: score 40.43 via gated worker.
- Adaptive deviations: vendor_cache reused for CNN last-good (no new
  market table); scan publish opt-in flag (existing scan behaviour
  unchanged); indices/movers/volatility polling not in this slice
  (task scoped to Fear & Greed) — same gate/envelope pattern applies.
- Tests: `tests/test_phase23.py` (12). Next phases (Sol): 4 EDGAR
  archive, 5 fundamentals, 6 pinned features, 7 cutover.

## Phase 4-5 EDGAR archive + XBRL fundamentals (2026-12-21)
- `screener/edgar_archive.py` — raw evidence content-addressed at
  `data/edgar_raw/<sha[:2]>/<sha256>` (SHA-256 verified on read,
  append-only; changed payload for a known accession = new revision
  row, never overwrite), accession ledger (`edgar_filings`, migration
  4), normalized `holdings_13f` / `form4_transactions`. Parsers:
  13F informationTable XML (value thousands->USD pre-2023-01-03),
  Form 4 ownership XML (P/S codes, derivative flag, 10b5-1 footnote
  refs); bulk-TSV rows can be ingested pre-normalized. Parse failure
  quarantines the filing with error recorded, raw kept. Ingestion is
  offline/transport-injected; fetching stays behind ProviderGate.
- Point-in-time views (filed_at <= cutoff; later amendments never
  rewrite earlier cutoffs): `holdings_13f_view` manager count primary
  (reported share sum labelled outlier-polluted), QoQ comparable-panel
  delta, coverage/quarantine/notice counts; amendment semantics never
  guessed — restatement replaces, adds_new_holdings supplements,
  unknown/no-base quarantines that manager-period. `form4_view`
  90d P/S aggregates; absence is `unavailable` unless a coverage
  watermark (itself knowable at cutoff) proves completeness.
  Descriptive only: no CAN SLIM I pass, Form 4 stays insider proxy.
- `screener/fundamentals_xbrl.py` — curated us-gaap facts stored
  point-in-time by filed_at; new/changed facts mark issuer dirty;
  `process_dirty` precomputes views (dirty view served stale, reads
  never fetch). TTM: 4 standalone quarters (YTD-subtraction
  derivations disclosed per quarter) -> annual+YTD-priorYTD ->
  annual labelled not-TTM; YTD never added to quarters. Metrics:
  revenue/gross/op/net/EPS/OCF/capex TTM + latest quarter YoY, FCF,
  margins, ROE (avg equity), current ratio, instants; every metric
  carries concept/periods/accessions/filed provenance. Same-period
  conflict excluded; later restatement wins. CAN SLIM C unchanged
  (disclosed single quarters only, no Q4 subtraction).
- CLI: `edgar-stats`, `fundamentals <cik>`, `fundamentals-worker`.
- Adaptive deviations: no live EDGAR discovery/polling loop in this
  slice (ingest API + views; discovery worker is the next wiring
  step, same gate pattern); companyfacts curated concepts only.
- Tests: `tests/test_phase45.py` (11); suite 136 green. Real-data
  smoke: cached AAPL EPS facts -> EPS TTM 8.97 (4 quarters, Q4
  derived disclosed). Next phases (Sol): 6 pinned features, 7 cutover.

## Phase 6-7 pinned features + API v1 (2026-12-21)
- `screener/features.py` (`muse.pinned_features.v1`, migration 5) —
  descriptive three-valued (pass/fail/unknown) features computed
  point-in-time at a cutoff and pinned immutably (content-addressed
  feature set, release -> set binding; later amendments never
  rewrite a published release): `sec13f_qoq_broadening`
  (comparable-panel manager-count delta > 0; manager count primary,
  share sums unused; unknown on missing CUSIP/FIGI mapping,
  <100-manager panel, >10% amendment quarantine, or
  corporate-action-sized delta e.g. XOM rename) and
  `form4_insider_buying_90d` (>=2 distinct code-P purchasers;
  positive evidence passes on incomplete coverage, absence fails
  only with a completeness watermark). Descriptive only: CAN SLIM I
  stays unknown/non-blocking, no I pass. `scan --publish-release`
  pins at the evidence cutoff (filing-side failure => features
  unavailable, technical release still publishes).
  CLI: `features AAPL...`, `identifiers-sync <json>` (CUSIP/FIGI;
  real DB synced 517/518 from the verified 13F mapping, VYLR
  unmapped). Caveat: EDGAR filings are not yet ingested into the
  archive (Phase 4 discovery/bulk-ingest wiring deferred), so on
  the real DB features currently read unknown
  (`insufficient_13f_periods` / coverage) -- honest, not faked;
  panel sec13f JSON is not used as a duplicate feature source.
- `screener/api_v1.py` (`muse.api.v1`) — read-only delivery layer,
  every section an independent envelope, reads never fetch
  upstream: `GET /v1/health`, `/v1/screener/current`,
  `/v1/screener/releases/{id}/rows` (hash-verified, paginated,
  symbol filter), `/v1/market` (fearGreed live envelope +
  indices/movers/volatility/sentiment release-snapshot sections
  labelled stale), `/v1/securities/{id|ticker}/details?include=
  13f,form4,fundamentals,holders` (section-isolated failures).
  Flag `SCREENER_API_V1=off|shadow|on` (default shadow): off =
  503 except health (instant rollback, legacy authoritative),
  shadow = served non-authoritative, on = authoritative.
  `shadow-compare [legacy.json]` diffs v1 rows vs legacy payload
  (close/securityId/RS/Minervini/CAN SLIM rules/pinned outcomes),
  records report; `api-rollback [id]` = audited pointer swap.
  No mutating HTTP route (no auth story yet). CLI: `api <path>`,
  `api-serve [--host --port]` (stdlib WSGI). Panel cutover is a
  later artifact edit; legacy fetch-path deletion waits for it.
- Tests: `tests/test_phase67.py` (10); suite 146 green.

## 13F bulk ingest + first release + shadow compare (2026-12-21)
- `screener/sec13f_bulk.py` + CLI `sec13f-ingest <zip...> --period
  2026-06-30 --period 2026-09-30 --mapping <panel sec13f-data.json>`:
  official SEC bulk ZIPs (Jun-Aug + Sep-Nov 2026 filing-date windows,
  SHA-256 4db97d56… / 868ed5ea…, archived content-addressed in
  `data/edgar_raw/`, 201MB) ledgered into EdgarArchive for both
  report periods, including late Q2 filings from the Sep-Nov window
  (217) and amendments with declared COVERPAGE type (340 HR/A:
  restatement replaces, new-holdings supplements; 0 quarantined).
  Normalized holdings scoped to the 518 mapped-universe CUSIPs
  (517 names + OKE historical 682680103 synced as expired
  identifier): 22,094 filings, 2,546,340 rows, DB 561MB incl.
  covering index (migration 6). Re-ingest idempotent. Full
  INFOTABLE (~3.8-4.2M rows/window) remains in the raw ZIPs;
  `--all-cusips` exists but was not used.
- Feature panel now SQL-distinct + in-process cache (~9s first
  build per process, then cached; API detail first call pays it).
  Comparable panel 8,794 managers (prototype/panel JSON: 8,698 --
  amendments excluded + late filings missing there). Pinned
  `sec13f_qoq_broadening`: pass 292 / fail 224 / unknown 2
  (XOM corporate-action artifact, VYLR no mapping). CAN SLIM I
  unknown 518/518, no I pass. Vs panel sec13f-data panelDelta
  (516 comparable): median |diff| 3, 51 exact, max 67 (OKE, both
  CUSIPs counted both quarters), 17 sign flips all with
  |panel delta| <= 5 -- diffs are the amendment/late-filing
  completeness the prototype lacked, not a regression.
- First release published: `scan --offline --publish-release`
  asOf 2026-12-17, release `20261221T042403Z-211cda704c7a`,
  feature set `feat-f8b7468ba3627e96`, coverage 518/518.
  `shadow-compare` vs panel legacy `scan-data.json`: verdict
  **match**, 518 compared, 0 field diffs (close 2dp / canSlim
  alias normalised), securityId + pinnedOutcomes reported as
  added fields (518 each), flag stays `shadow` (not authoritative;
  panel cutover still a later artifact edit).
- Tests: `tests/test_sec13f_bulk.py` (4); suite 150 green.
  Caveats: Q3 late filings (Dec-Feb window) not yet ingested;
  Form 4 still un-ingested (feature unknown 518); normalized
  layer is universe-scoped, not the full 13F universe.

## Market-wide 13F H0-H1 (2026-12-21)
- H0 ingest all CUSIPs: `sec13f-ingest data/sec13f/*.zip --period
  2026-06-30 --period 2026-09-30 --mapping <panel sec13f-data.json>
  --all-cusips` (symlinks in `data/sec13f/` point at the archived
  raw ZIPs; mapping still syncs historical CUSIPs). INFOTABLE is
  streamed/chunk-inserted, ZIP stream-hashed, never loaded whole.
  Measured: 852s for both windows, 7,355,995 normalized rows
  (Q2 3,672,338 / 31,168 CUSIPs; Q3 3,683,657 / 27,592 CUSIPs;
  22,094 filings), DB 561MB -> 1.78GB. Pre-ingest backup:
  `data/backups/screener.db.bak-20261221-pre-marketwide13f`.
- H1 aggregate: `sec13f-aggregate` -> `holdings_13f_cusip_agg`
  (migration 7), one row per CUSIP for Q3 vs Q2 at the 2026-11-30
  evidence cutoff: 25,630 CUSIPs (20,213 current, 5,417 prior-only
  exits kept with manager_count=0), comparable panel 8,794,
  managers reported 8,881 / prior 8,962, quarantined 0. Long SH,
  no options, shares>0; manager count + panel delta only, no
  share/value sums. Python-streamed distinct sets: 23s (the SQL
  COUNT(DISTINCT)+GROUP BY version measured 659s, identical
  output). Re-running replaces the same (period, prior, cutoff).
- Publish 518 unchanged in shape: feature panel inversion is now
  scoped to the requested CUSIPs (market-wide table is not
  inverted to publish 518 names), and holder matching is
  CUSIP-primary (FIGI fallback only when no CUSIP; FIGI union had
  added +1 manager on 14/518 names vs the per-CUSIP aggregate).
  Release `20261221T050703Z-e34c99434022` asOf 2026-12-17,
  coverage 518/518, pinned broadening pass 292 / fail 224 /
  unknown 2 (XOM artifact, VYLR unmapped), CAN SLIM I unknown
  518/518. Aggregate vs pinned evidence agree for every name
  except OKE (feature unions historical+current CUSIP, aggregate
  is per-CUSIP by design). Scan+publish measured 42s.
- Tests: `tests/test_sec13f_bulk.py` +1 (market-wide ingest,
  aggregate semantics, aggregate/feature agreement); suite 151.
  Caveats: Q3 late filings (Dec-Feb window) still not ingested;
  Form 4 still un-ingested; ingest is index-bound (~14min/2
  windows on this sandbox) -- quarterly cadence, not daily.

## Market-wide 13F H2-H5 (2026-12-21)
- H2 reconciliation/backfill (`screener/institutional_ops.py`,
  migration 8 audit tables): `sec13f-backfill-plan` names the
  official bulk filing-date window for each of the last 8 report
  periods with ingested/partial/missing status (real DB: Q2+Q3
  2026 ingested, 6 earlier quarters missing -- plan only, nothing
  downloaded); `sec13f-reconcile <zip> --period ...` diffs the
  ledger against the ZIP SUBMISSION inventory, enqueues durable
  single-flight backfill jobs for missing accessions, reports
  extras without deleting, and marks the watermark complete only
  with zero missing. Real Q3 2026: expected=actual=10,937,
  complete, 0 backfill jobs. Replay stays the idempotent
  `sec13f-ingest`.
- H3 denominators/comparisons: `holdings-denominators` reports
  four separate denominators -- inventory (reconciliation),
  effective chains, filing progress vs prior cohort, mapping/
  output -- plus comparable-panel QoQ categories
  (broadening/narrowing/new/exited/unchanged/not_comparable;
  manager counts only, no share sums). Real Q3 vs Q2: inventory
  10,937/10,937, effective 8,881 quarantined 0 notices 1,936,
  panel 8,794/8,962, mapping 517/518, aggregate 25,630 CUSIPs;
  comparisons broadening 7,132 / narrowing 4,744 / new 2,275 /
  exited 4,122 / unchanged 7,357. CAN SLIM I unknown.
- H4 Yahoo scheduler-only: reads/API never enqueue (100 cold
  reads admit 0 jobs; pending only when scheduler queued it).
  `holders-schedule [symbols...] [--cycle-days 7] [--force]`
  spreads a sweep over the cycle, skips fresh/negative, audit in
  `holders_schedule_runs`; worker/gate/429 cooldown unchanged.
  Yahoo fallback retained (not deleted) as contained
  `display_fallback`: post-deadline SEC-unavailable only, separate
  object, `mergedIntoSec=False`, never for verified-zero /
  not-yet-complete / mapping-ambiguous. Real sweep scheduled:
  518/518 enqueued over 7 days, worker not run (no Yahoo calls).
- H5 drills: `holdings-drills` -- DB quick_check, release-pointer
  hash, raw-archive hash sample, scheduler-only + 429 zero-call,
  atomic-publish failure leaves pointer, 25 concurrent readers
  admit 0 jobs; recorded in `drill_reports`. Real DB: pass 6/6.
  Drill exposed connect() taking a write lock on every open
  (migration DDL); fixed with a read-only applied-migrations
  fast path.
- Tests: `tests/test_h2h5_ops.py` (10) + Phase 0-1 service tests
  updated to the scheduler-only invariant; suite 161 green.
  Caveats: 6 backfill quarters not downloaded/ingested (each
  ~100MB ZIP + ~14min/2-window ingest on this sandbox -- operator
  decision); backfill jobs are durable markers awaiting bulk
  ingest, no per-accession fetcher; Yahoo worker transport still
  not live-verified from the engine.


## I v1 + peer-review remediation (2026-12-22, Sol plan phases 0–8)

- **I evaluator** `screener/institutional.py`:
  `i.public_13f_broadening.v1`, mode `I_V1_MODE=off|shadow|enforced`
  (default **enforced** since 2026-12-22,
  Karlos-directed; promotion gate unmet at enforcement — see
  below). Pass: H1≥20 distinct managers and gain
  ≥max(5, ceil(5%·H0)) on the comparable 13F cohort (≥95% resolution
  gate); incomplete/quarantined evidence → unknown (never coerced);
  definitively out of scope → not_applicable. Ownership-%/top-1 are
  nullable diagnostics only, never gates. Pinned into every release
  feature set with a reconciling outcome ledger.
- **I shadow materialization (Sol A+C timeout fix)**: `i-shadow`
  used to recompute over the 7.36M-row `holdings_13f` table and
  timed out at 280s. Now `python3 -m screener i-materialize`
  (offline) folds the materialized comparable cohort
  (`holdings_13f_cusip_agg`, 518 indexed CUSIP lookups) into an
  immutable pinned run (`i_shadow_runs`/`i_shadow_results`,
  migration 10), and `python3 -m screener i-shadow` reads only
  that run, deadline-bounded (`--deadline-seconds`, default 10),
  `scannedHoldingsRows: 0`. Measured 2026-12-22: materialize
  478ms, i-shadow 2.8ms; ledger pass 92 / fail 423 / unknown 3
  (OKE historical-CUSIP union unavailable from aggregate counts,
  VYLR unmapped, XOM artifact) = 518 reconciles. No pinned run →
  honest `unavailable` (exit 2), never a slow-path fallback.
  Promotion gate evidence is reported from recorded runs only:
  1/2 quarter pairs (2026-06-30→2026-09-30), 0/2 scheduled
  candidates — manual runs and same-slice re-runs never count as
  scheduled candidates. The gate was NOT met when Karlos directed
  enforcement on 2026-12-22 ("幫我實裝埋 I"); I is enforced by
  operator decision, not by gate pass, and outputs label that
  provenance. Rollback: `I_V1_MODE=shadow`.
- **Yahoo bars gate**: spacing + worker cap + durable Retry-After
  cooldown + kill switch (above). Not the holders 1req/5s policy.
- **SEC cache TTL by class**: immutable filing bytes never expire;
  mutable metadata/facts/discovery revalidate after 24h,
  stale-on-error. Contact via `SCREENER_CONTACT_EMAIL`.
- **PIT parity**: `python3 -m screener pit-parity --period <date>`
  checks archive amendment resolution against an independent
  reference; later restatements never rewrite earlier cutoffs.
- **Holdings decoupled from bars**: 13F aggregate/feature pinning
  never depend on bars success (pin failure is isolated in publish).
- Dead stubs removed (`fundamentals.py`, `edgar_thin.py`,
  `sentiment.py`, `core/`); `pyproject.toml` declares dependencies;
  scan builds one DataFrame per symbol.
- Deferred honestly: HK/crypto/commodity, MTF, panel hosting.

## Ownership profile Phase 0-2 + mandate proxy (2026-12-22)
- `screener/ownership.py` (migration 11): display-only diagnostic
  blocks beside enforced I v1 (byte-for-byte unchanged, never a
  gate): concentration (top1/5/10 of reported shares, HHI,
  effective holders, top-10 names via manager dimension extracted
  from bulk-ZIP COVERPAGE), QoQ cohort flow (new/add/trim/exit,
  5% deadband, conflict flag), XBRL shares-outstanding denominator
  (exact period-end, else <=7d preceding labelled; multi-class
  unknown; >100% flagged never clamped), mandate proxy
  (known_passive/active/mixed/unknown from N-PORT evidence only:
  coverage >=0.80, <=180d stale, 0.90/0.10 passive-AUM thresholds;
  no evidence = unknown, never guessed; broad book >1,500 CUSIPs
  is a badge, never passive; double-count guard reconciles).
- CLI: `ownership-dimension`, `ownership-xbrl-fetch`,
  `ownership-materialize`, `ownership-read [SYM]`,
  `ownership-export`, `ownership-nport-ingest <json>`.
  API detail `include=ownership` serves the pinned run only.
- Spec/limits: `docs/ownership-profile.md`. No N-PORT evidence
  ingested yet, so mandate composition is honestly unknown.

## Ownership P1-P6 (2026-12-23)
- P1 N-PORT bulk (2026Q2+Q3 filing windows): 13,200 series,
  736 index-named (`index_tracking`, explicit-name evidence),
  rest unclassified (never assumed active); fund lens 514/518,
  non-additive with 13F. Manager mandate still unknown:
  no coverage-mapped N-PORT evidence (registry table ready).
- P2 denominator approx 8-30d labelled tier: +16 tickers
  (strict 246/518 unchanged, approx separate field).
- P3 conflict v2 material-only (legacy 498/514 retained for
  comparison; v2 calibrated thresholds, audit owed).
- P4 form345 bulk Q2+Q3 2026: 38,806 transactions universe
  issuers, insider known 475/518, cluster shadow 1; DEF 14A
  pilot 32/50 parsed, 18 typed unknown.
- P5 retention inventory/trim: 8-quarter recoverable policy;
  download copies removed only when content-archived.
- P6 backfill 2025-12-31 + 2026-03-31 market-wide 13F
  (3.26M + 3.32M rows); 4Q trend known 514/518.
- CLI: `ownership-nport-bulk`, `ownership-form4-bulk`,
  `ownership-def14a-pilot`, `ownership-retention [--trim]`.
  Run `own-0ffecea058c85249`; conflict v2 material 20/514.

## Ownership next (2026-12-26)

Spec/results: `docs/ownership-next.md`. Diagnostic-only; I v1
byte-unchanged, ledger 92/423/3.

- `ownership-distribution`: SEC 13F primary distribution from
  pinned profile (518 disposition: 514 known + 4 unknown;
  strict n=246 with 20 >100% excluded from main stats, never
  clamped; approx 8-30d n=16 separate, 2 >100% excluded).
  Yahoo demoted to diagnostics only (exact sample 37/518,
  report 2026-09-30, retrieved 2026-12-21, 9 above 100%
  unclipped; never canonical/median/I). Zero routine Yahoo
  jobs: `holders-schedule` enqueues nothing without explicit
  `--allow-routine-yahoo`; 518 previously pending routine jobs
  retired via `holders-cancel-routine`, worker not run.
- `ownership-adviser-mapping [--download]`: N-CEN/ADV exact
  FILE_NUM→SEC#→single-CIK chain, no name guessing; 7,440
  series → 333 managers mapped; source-facts allowlist only,
  mandate evidence generated 0 (prospectus lane separate).
- `ownership-conflict-pack`: blinded two-axis adjudication
  pack (120) + internal rule labels (not human); human labels
  returned 0.
- `i-v2-shadow`: `i.broadening_persistence.v2` shadow ledger
  (latest slice pass 40 / fail 473 / unknown 5) + v1 migration
  matrix; never gates, Yahoo/N-CEN not inputs.
- Hosting: design only, no deploy/account/schedule.

## Monorepo: panel source (2026-12-28)

Panel source lives in `panel/` (client/server/drizzle/configs); the live
Space at `~/workspace/ts-spaces/stock-screener` is the deployment target,
never symlinked. `scripts/panel-sync.sh check|deploy|sync-back` keeps the
two in sync with a drift check (builder state - `server/.generated/`,
`audits/`, `.harness/`, `.space-build*/`, `.bun-cache/`, `app.db`,
`node_modules` - is never synced); embedded data releases are gitignored
and regenerated from engine outputs by `scripts/panel-reseed.py`
(`--check` drift report / `--write` all-or-nothing, fail-closed;
`institutional-data.json` has no file source and is carried over, never
fabricated). CI (`.github/workflows/ci.yml`, no secrets/data) runs the
Python tests plus panel typecheck and data-independent panel tests
against labelled stubs. See `docs/monorepo.md`.
