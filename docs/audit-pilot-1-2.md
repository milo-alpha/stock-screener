# Items 1+2: conflict audit batch30 + prospectus pilot (2026-12-28)

Sol–Neon consensus implementation. I v1 unchanged/enforced;
everything here diagnostic/shadow, no gate, no composite.

## 1. Blinded 30-case conflict audit (checkpoint, not validation)

- Frozen 120 register (run `own-0ffecea058c85249`): frame
  material_conflict_v2 20 / over_100pct 9 / legacy_only 86 /
  comparable 5. No unavailable/non-comparable stratum exists in
  the frame, so the Sol 10/10/10 split was adapted to seeded
  stratified quotas 10/5/10/5 = 30 (`audit30-880cff087cbc`).
- Blinded packet `outputs/conflict-audit-batch30-blinded.json`:
  no symbol, stratum, system finding or I outcome; derived raw
  evidence only. Two independent blinded agent reviewers (R1/R2,
  not human adjudicators — labelled as such) + adjudicator (ADJ),
  two-axis labels: comparability
  (comparable/non_comparable/insufficient_evidence), then finding
  (material_contradiction/minor_discrepancy/no_contradiction/
  integrity_error, comparable only).
- Result: comparable 21, insufficient_evidence 9,
  non_comparable 0; material 5, minor 12, no_contradiction 4,
  integrity_error 0. Reviewer agreement 100% raw, kappa 1.0 both
  axes, adjudicator changed nothing. Honest caveat: the rubric is
  near-deterministic, so perfect agreement evidences rubric
  usability, not independent human judgment.
- Weighted back to the 120 frame: precision 0.345, recall 1.00
  (tp 10 / fp 19 / fn 0 weighted). The v2 material/over-100%
  flags mostly adjudicate as minor discrepancy, not material
  contradiction. Decision: **revise_and_reshadow** — do not
  retain the conflict flag as-is; no integrity defects routed.
- CLI: `conflict-audit-batch30`, `conflict-audit-import
  [--kind adjudicator]`, `conflict-audit-checkpoint`.
  Output `outputs/conflict-audit-checkpoint.json`.

## 2. 10-series prospectus mandate pilot

- Selection frozen before reading mandates: largest eligible
  direct-holdings contribution at 2026-09-30, conventional
  open-end (ETF/QQQ excluded), 5 suspected index (N-CEN
  IS_INDEX=Y and/or explicit index name — corroboration only)
  + 5 suspected active.
- Evidence: prospectus (497K preferred) filed in the year to
  2026-09-30, naming the exact series (inline-XBRL header
  stripped); section-scoped mandate language, earliest explicit
  language wins; combined-prospectus wrong-series risk checked
  at signoff. N-CEN never creates a label; no manager mandate
  inferred.
- Pre-signoff: supported_index 5/5, supported_active 4/5,
  New Perspective Fund unclassified (no explicit active
  language near series — not guessed). Supported final requires
  two distinct signoff reviewers agreeing; gate >=8/10.
- CLI: `prospectus-pilot`, `prospectus-signoff-import`.
  Output `outputs/prospectus-pilot.json` with accession, filed
  date, URL and excerpt per series.

## 3. Prospectus mandate batch2: next 40 series (2026-12-28)

- Queue frozen before reading any batch-2 prospectus (hash
  `ad72bded2e9e3364bfab748642949184eea711f9a853859df36ff9fe8ef2aaf6`):
  next by direct-holdings contribution at 2026-09-30, conventional
  open-end as pilot. The eligible suspected-index pool has only
  17 series in total, so a literal 20+20 was impossible without
  admitting ETFs (excluded in the pilot); batch2 is therefore all
  12 remaining suspected-index series (ranks 6-17, pool exhausted
  -- a census of the remainder) + next 28 suspected-active
  (ranks 6-33) = 40.
- Evidence rules as pilot, hardened after excerpt review caught
  real wrong-series/false-positive flaws (queue unchanged):
  exact-series anchor with end word-boundary (`Oakmark Fund` no
  longer anchors on "Oakmark funds" in the Oakmark Bond summary);
  heading anchor required (Wellesley Income mentioned in a Target
  Maturity ETF summary and Fidelity named only in an exhibit list
  no longer count as evidence documents); supplement/sticker
  filings skipped for the base prospectus; objective-section
  windows outrank continuation/risk windows; historical
  ("Prior to April 11, 2016, the Fund employed an active
  management strategy" -- Calvert Global Water, actually index),
  generic ("actively managed funds are subject...") and negated
  language filtered; windows naming a competing series before
  the mandate phrase deprioritised (Calvert combined-prospectus
  cover list). Every evidence prospectus filed <=2026-09-30;
  N-CEN corroboration only; no manager mandate inferred.
- Pre-signoff result (`outputs/prospectus-batch2.json`):
  supported 26/40. Suspected index (12): supported_index 9,
  supported_active 1 (Gotham Index Plus -- objective is to
  outperform the S&P 500, name suspicion wrong), unclassified 2
  (Allspring Index Asset Allocation, Gotham Enhanced S&P 500
  hybrid). Suspected active (28): supported_active 16,
  unclassified 12 (no explicit mandate language in the anchored
  section -- honest, not guessed; several are known active
  managers whose summary prospectus simply never says so).
  Wrong-series check: 0/40 flagged after hardening
  (exact anchor + heading anchor + no competing series before
  the mandate phrase in every accepted window).
- Signoff: supportedFinal requires two distinct signoff agents
  agreeing with no dissent. Packet for two independent agents:
  `outputs/prospectus-batch2-signoff-packet.json`; import via
  `prospectus-batch2-signoff-import`. Pending at commit time --
  26/40 is pre-signoff, not supportedFinal.
- CLI: `prospectus-batch2`, `prospectus-batch2-signoff-import`.
  Pilot tables/output unchanged; note the hardened extractor
  would now classify pilot series New Perspective Fund as
  supported_active ("actively manages") -- pilot result stands
  as recorded. I v1 unchanged; panel untouched.
