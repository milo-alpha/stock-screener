# Ownership R1–R8 (2026-12-23)

Sol/Neon consensus next steps, Karlos: implement all, Neon
scripting (adapted to this codebase). Diagnostic-only throughout;
CAN SLIM I v1 (`i.public_13f_broadening.v1`, enforced) unchanged —
file hashes in the baseline manifest prove it.

- **Baseline manifest** (`ownership-baseline`): pinned ownership
  run, I ledger outcomes, table counts, source-file and ZIP
  SHA-256s, manifest hash. Frozen reference for diffs.
- **R1 series→manager crosswalk** (`ownership-crosswalk`):
  series net assets extracted from N-PORT bulk
  `FUND_REPORTED_INFO.tsv`; registrant→manager tiers
  `exact_name` / `holdings_containment_candidate` / `unmapped`.
  Registrants are fund trusts, not advisers — exact-name matches
  are rare by construction. Mandate evidence is generated only
  from exact matches with index-named net assets ≥90% of the
  registrant total and coverage ≥0.80 vs the manager's 13F book
  (lower-bound passive share ⇒ `known_passive` provable).
  Containment candidates and unclassified series never become
  mandate labels; the rest stays `mandate_unknown`.
- **R2 conflict audit** (`ownership-audit`): stratified seeded
  frame over the pinned run (material v2 / over-100% /
  legacy-only / comparable / unknown), 120-symbol blinded sample
  frozen in `conflict_audit_sample`. Precision/recall are
  computed only from returned adjudication labels
  (`conflict_audit_score`); none are invented.
- **R3 DEF 14A full universe** (`ownership-def14a-pilot
  --limit 600` + `--offset` parallel slice,
  `ownership-def14a-dispositions`): every ticker gets a typed
  disposition — parsed / unknown (group row not extracted) /
  not_attempted_or_no_proxy / no_issuer_cik. Unknown is never
  guessed.
- **R4 ZIP archive** (`ownership-zip-archive [--trim]`):
  downloads inventoried with SHA-256, copied content-addressed
  into `data/edgar_raw`, hash-verified, only then download copy
  trimmed. Archived ZIP = source of truth, 8Q recoverable.
- **R5 materialize optimize**: pinned aggregate cache
  (`ownership_holdings_agg` / `ownership_breadth_agg` /
  `ownership_agg_meta`, keyed by period+cutoff+wanted-CUSIP-set
  hash). First materialize scans and populates; repeats load the
  aggregate. Payload identical either way. Pinned reads were
  already ~0.3ms; export ~67ms (benchmark CLI).
- **R6 hosting**: `docs/hosting-design.md` — design only, no
  paid deploy/account/schedule without Karlos.
- **R7 13D/G pilot** (`ownership-13dg`): subject-company EDGAR
  atom feed per issuer, latest SC 13D/G filings listed,
  percent-of-class + reporting person parsed from the latest
  primary document where stated, typed unknown otherwise.
  Separate 5%+ lens, never summed with 13F; shown in panel
  ownership detail.
- **R8 I v2 preregistration**: `docs/i-v2-preregistration.md` —
  protocol only, no enforcement, no threshold tuning on
  outcomes.

## Honest limits

- Manager mandate remains mostly `mandate_unknown`: adviser-level
  mapping needs N-CEN/ADV evidence not yet ingested; the
  crosswalk does not fabricate it.
- Conflict v2 precision/recall await human adjudication labels.
- DEF 14A group extraction is best-effort; unknown dispositions
  are the honest remainder.
- 13D/G percent parsing covers the standard cover layout;
  non-standard documents stay unknown.

## Measured results (2026-12-23 run)

- R1: 1,248 registrants — exact_name 6,
  holdings_containment_candidate 7 (specificity-gated),
  unmapped 1,235; mandate evidence generated 0 (no exact match
  met index-share + coverage gates). Series assets: 15,520 rows.
- R2: frame material 20 / over-100% 9 / legacy-only 469 /
  comparable 16 / unknown 4; sample 120 (all material +
  over-100%, 86 legacy-only, 5 comparable), seed 20261223,
  labels returned 0 — precision/recall pending adjudication.
- R3: dispositions parsed 321 / unknown 179 / no_proxy_found 18
  = 518. DEF 14A docs cached under data/def14a (~1.3GB).
- R4: 4 ZIPs archived content-addressed + hash-verified,
  download copies trimmed, 923,231,093 bytes reclaimed.
- R5: pinned read ~0.3ms, export ~67ms; aggregate cache
  populates on first materialize, repeats load pinned agg.
