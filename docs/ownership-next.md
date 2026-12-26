# Ownership next steps (2026-12-26, Karlos go-ahead; Sol/Neon consensus)

Diagnostic-only throughout. CAN SLIM I v1
(`i.public_13f_broadening.v1`, Karlos-directed enforced,
promotion gate unmet and labelled) is byte-unchanged:
`institutional.py`, `i_shadow.py`, `rules.py` hashes identical
before/after this work. Ledger remains pass 92 / fail 423 /
unknown 3. Unknown is never coerced; no composite score.

## 1. SEC 13F primary distribution (`ownership-distribution`)

From pinned run `own-12393db3d59fd599`, period 2026-09-30,
cutoff 2026-11-30. Output `outputs/ownership-distribution.json`
(gitignored like other outputs; regenerate via CLI).

- Disposition 518/518: known 514, unknown 4
  (`no_cusip_figi_mapping`: ANT, MDLN, SYY, VYLR).
- Denominator tiers (known): strict_exact 225,
  strict_preceding_7d 21, approx_preceding_8_30d 16,
  unknown 252.
- holderCount n=514: min 337, q1 914.25, median 1206,
  q3 1909.5, p90 2939.3, max 6361.
- Strict institutionalPct n=246. The 20 values >100% are
  denominator-mismatch/flagged: listed explicitly (AKAM 114.57%,
  ALGN, CDW, CPT, CRL, CTSH, DECK, EXPE, GDDY, HSIC, HST, IFF,
  KDP, MOS, NCLH, ROP, SBAC, SYF, TSCO, VTR) and EXCLUDED from
  main stats — never clamped, not counted as-is. Main n=226:
  median 84.94%, q1 75.95%, q3 92.81%, p10 66.53%, p90 96.20%.
- Approx 8–30d tier separate/labelled n=16; its 2 values >100%
  (COO 103.71%, FDS 111.11%) excluded the same way. Main n=14:
  median 83.13%.
- top10PctReported n=514 median 49.56% (q1 45.86%, q3 53.49%);
  HHI median 0.0347; effectiveHolders median 28.78.

### Yahoo disposition (demoted, diagnostics only)

SEC 13F is primary/canonical. Yahoo holders sample: exact
37/518, report date 2026-09-30, retrieved 2026-12-21, 9 values
above 100% shown unclipped — diagnostic only, never canonical,
never in any median/bucket, never an I input. Zero routine
Yahoo jobs: `holders-schedule` now enqueues nothing by default
(explicit `--allow-routine-yahoo` required). Existing jobs
state, honestly: 518 pending `yahoo_holders` jobs from the
earlier H4 sweep were found and retired to `dead` via
`holders-cancel-routine` (worker NOT run, no Yahoo calls);
vendor cache holds no Yahoo rows. The Yahoo worker was not run
in this work.

## 2. N-CEN/ADV adviser mapping (`ownership-adviser-mapping`)

Exact-identifier chain only, no name guessing:
N-PORT series → latest N-CEN filing (period ≤2026-09-30, filed
≤2026-11-30; bulk quarters 2025q4–2026q3) adviser `FILE_NUM`
(801-/802-) → SEC Form ADV September 2026 roster `SEC#` →
single reported `CIK#` → must be a 2026-09-30 13F manager.
Downloads sequential/cached under `data/adviser_mapping/`,
declared UA from env (`SCREENER_CONTACT_EMAIL`), 0.5s spacing.

- N-CEN series (latest): 12,422; ADV SEC numbers: 23,834;
  N-PORT series: 13,414; edges stored: 20,391
  (`adviser_series_edges`, migration 14).
- Mapped exactly: **7,440 series → 333 managers** (Advisor
  edges). Of mapped series, 1,877 have N-CEN `IS_INDEX=Y`
  as filed.
- Series advisor disposition: mapped 7,440; `adv_no_cik`
  2,693; `adv_multi_cik_ambiguous` 820; `no_advisor_edge`
  1,466 (incl. 1,462 series absent from latest N-CEN);
  `file_num_not_in_adv` 434; `cik_not_13f_manager` 561.
- **Mandate evidence generated: 0.** Allowlist source facts
  only (N-CEN index fund type, adviser/subadviser edges; ADV
  identity/status/dates). No mandate label is derived from
  identity mapping or `IS_INDEX` alone; prospectus mandate is
  a separate lane. Blocker named, not papered over.
- Limit: N-CEN bulk through 2026q3 submissions; Oct–Nov 2026
  filings are not in bulk yet, so some series use their prior
  annual filing (dated in every edge).

## 3. Conflict audit (`ownership-conflict-pack`)

Frozen sample 120 (run `own-0ffecea058c85249`; strata material
20 / over-100% 9 / legacy-only 86 / comparable 5).

- Blinded pack `outputs/conflict-audit-pack.json`: raw evidence,
  shuffled, v2 finding/stratum/flags/internal labels removed.
  Two-axis human labelling: materiality (material /
  not_material / indeterminate) × cause (denominator_over100 /
  count_shareflow_disagreement / two_sided_flow_only /
  denominator_over100_borderline / comparable_no_conflict /
  insufficient_evidence).
- Internal labels `outputs/conflict-audit-internal-labels.json`
  + `conflict_audit_internal_labels`, rubric
  `conflict_internal_rubric.v1`, kind
  `internal_rule_not_human`: material 13 (denominator 11,
  count/share-flow 2), not_material 98, indeterminate 9
  (borderline denominator). Triage only — NOT human
  adjudication, NOT precision/recall truth.
- Human labels returned: **0** (sample `label` column
  untouched). Precision/recall still await adjudication.

## 4. I v2 candidate shadow (`i-v2-shadow`)

Candidate `i.broadening_persistence.v2` (frozen in
`docs/i-v2-preregistration.md`): v1-formula broadening
(H1≥20, gain≥max(5, ceil(5%·H0)), thresholds untuned) in both
adjacent pairs. Inputs: `ownership_holdings_agg` only — Yahoo
and N-CEN/ADV are not inputs; no mandate labels. Shadow only,
never gates; scheduled candidates 0; promotion gate not met.

- Slice 2025-12-31→2026-03-31→2026-06-30: pass 60 / fail 447 /
  unknown 11 = 518.
- Slice 2026-03-31→2026-06-30→2026-09-30: pass 40 / fail 473 /
  unknown 5 = 518. Unknown rate 0.97%, pass rate 7.72%
  (inside preregistration kill bars; reported, not tuned).
- Migration vs v1 (92/423/3): pass→pass 39, pass→fail 52
  (persistence not met), pass→unknown 1, fail→fail 421,
  fail→unknown 2, unknown→pass 1 (XOM: v1 evidence-gate
  unknown, shadow pairs evaluable), unknown→unknown 2.
  Every flip carries a named cause in the run summary.
- Limits: universe-CUSIP-scoped panel (differs from v1
  market-wide comparable panel); single aggregate cutoff
  2026-11-30 for all periods, so slices are shadow diagnostics,
  not preregistration PIT evaluation pairs. The
  active-broadening example remains blocked: mandate evidence
  coverage is 0 (prospectus lane separate).

## 5. Hosting

Design only (`docs/hosting-design.md`, updated status note).
No paid deploy, no account, no schedule created.
