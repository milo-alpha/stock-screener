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
