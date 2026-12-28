# CAN SLIM I v2 preregistration protocol (R8, 2026-12-23)

Status: **protocol only. No v2 rule is enforced, shadow-promoted, or
used for gating/ranking.** I v1 (`i.public_13f_broadening.v1`,
Karlos-directed enforced 2026-12-22, promotion gate unmet and
labelled) remains the sole CAN SLIM I definition until Karlos rules
otherwise. This document freezes, in advance, how a v2 candidate
would be evaluated so thresholds cannot be tuned on outcomes.

## Candidate family (frozen definitions)

A v2 candidate must be one named rule, e.g.
`i.active_broadening.v2` = v1 broadening restricted to managers
with mandate evidence `known_active`/`known_mixed`, or
`i.fund_participation.v2` = N-PORT active-series participation
growth. Exact formula, cohort, denominator, unknown handling and
evidence gates are written into the candidate's own spec **before**
any outcome data is inspected. Ownership diagnostics (concentration,
cohort flow, mandate composition, fund lens, trend4q, insider,
DEF 14A, 13D/G pilot) are inputs to design, never retro-fitted
gates.

## Evaluation protocol (predeclared)

1. **Data**: ≥2 real adjacent quarter pairs beyond the pair used to
   design the candidate; point-in-time cutoffs locked per pair;
   amendments effective only from filing date; no look-ahead.
2. **Parity**: candidate computed offline from pinned aggregates;
   518/518 API/panel/export parity; v1 outputs byte-identical with
   candidate on or off.
3. **Reporting**: pass/fail/unknown/not_applicable counts per pair,
   v1→v2 migration matrix, every flip explained by a named cause
   (mandate evidence, cohort change, denominator), unknown rate and
   coverage by sector/market-cap bucket.
4. **Predeclared improvement bar** (example, to be confirmed by
   Karlos before the run): ≥20% relative reduction in data-driven
   reversals vs v1 across pairs, ≤5pp evaluability (known-rate)
   loss, zero unexplained flips. Return-based backtests, if run,
   are secondary and must use frozen entry/exit rules with costs;
   they cannot rescue a candidate that fails the data-quality bar.
5. **Shadow first**: candidate runs shadow (computed, displayed as
   shadow, never gating) for ≥2 scheduled candidates over distinct
   evidence slices. Manual reruns and copied manifests do not count.
6. **Promotion**: only Karlos promotes. Promotion record must state
   candidate id, evidence pairs, gate results, and rollback lever
   (`I_V1_MODE` / rule version switch) before enforcement.
7. **Kill criteria**: unknown rate >25%, pass rate outside 5–50%
   without a documented cause, mandate evidence coverage <50% of
   effective managers for a mandate-based candidate, or any
   PIT/cutoff violation — candidate is withdrawn, not retuned on
   the same pairs.

## What is explicitly not authorised by this document

Enforcing v2, changing v1 thresholds, using diagnostics as
tie-breakers, scheduling candidate runs, or downloading backfill
solely to manufacture evaluation pairs. Each needs Karlos's word.

## Shadow candidate run (2026-12-26, Karlos go-ahead)

Candidate frozen before outcomes inspected:
`i.broadening_persistence.v2` = v1-formula broadening
(H1 >= 20, gain >= max(5, ceil(5% of H0)); v1 thresholds
unchanged, no outcome tuning) in BOTH adjacent quarter pairs.
Inputs: `ownership_holdings_agg` only; Yahoo and N-CEN/ADV are
not inputs; no mandate labels (the active-broadening example
remains blocked — mandate evidence coverage 0, prospectus lane
separate). Shadow only: never gates, scheduled candidates 0,
promotion gate not met, I v1 byte-unchanged.

Measured shadow slices (518 each): 2025-12-31→2026-03-31→
2026-06-30 pass 60 / fail 447 / unknown 11;
2026-03-31→2026-06-30→2026-09-30 pass 40 / fail 473 /
unknown 5. Migration vs v1 (92/423/3): pass→pass 39,
pass→fail 52, pass→unknown 1, fail→fail 421, fail→unknown 2,
unknown→pass 1, unknown→unknown 2; every flip cause-named in
the run summary (`i-v2-shadow`, `i_v2_shadow_runs`).

Limits, honestly: universe-CUSIP-scoped panel (not the v1
market-wide comparable panel) and a single aggregate cutoff
(2026-11-30) for all periods — these are shadow diagnostic
slices, NOT the PIT evaluation pairs this protocol requires
for promotion. No threshold was tuned on these outcomes.

## Primary challenger shadow + audit (2026-12-28, Karlos go-ahead)

Sol/Neon consensus after auditing the frozen-v2 slice: fail is
not missing data (unknown 5/518); the binding constraint is the
second full magnitude hurdle. Of 170 one-pair fails, 117 passed
the prior pair and failed the latest (sponsorship fading), 53
passed the latest and failed the prior. All 52 v1-pass ->
v2-fail names passed the latest pair; 25 had a negative prior
gain (reversal) and 27 a positive gain below the hurdle
(accumulation). Frozen v2 rejects both alike.

Sole primary challenger, frozen here before evaluation:
`i.broadening_latest_prior_positive.v2c` = latest pair full v1
broadening (H1 >= 20, gain >= max(5, ceil(5% of H0))) AND prior
pair matched gain strictly > 0; unknown handling identical to
frozen v2. Shadow only, never gates; I v1 byte-unchanged.
Capped prior hurdles {0,1,2,3,5}% of prior holders (ceil, no
minimum-5 floor, no prior H>=20) are a preregistered sensitivity
grid, diagnostic only — no cap may be cherry-picked for
promotion. The motivating slice is development evidence; it
cannot validate or tune the challenger.

Measured shadow (`i-challenger-shadow`, run
iv2chal-a1bb48b0ef2fddc1): slice to 2026-06-30 challenger
pass 103 / fail 404 / unknown 11 (frozen v2 60/447/11);
slice to 2026-09-30 pass 67 / fail 446 / unknown 5 (frozen v2
40/473/5). Sensitivity pass counts latest slice by cap
0/1/2/3/5%: 67/60/53/50/40, monotonic. Migration latest:
v1->challenger pass->pass 66, pass->fail 25 (the prior-negative
reversals), pass->unknown 1; frozen-v2->challenger fail->pass
27 (the positive-below-hurdle accumulators), pass->pass 40.
Audit cells (sign x distance-to-hurdle x prior-holder band)
reconcile to 170 and 52; sparse cells n<5 flagged.

Limits unchanged: universe-scoped panel, single cutoff
2026-11-30, NOT PIT evaluation pairs. Promotion still requires
the protocol above (PIT pairs, prospective rollovers, rollback,
Karlos approval). Panel shows dated pair results in expandable
13F detail only; no row badge, composite, or live-count change.
