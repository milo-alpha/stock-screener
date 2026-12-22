# Implementation plan (Sol, consensus Neon 90% / Sol 80%)
Full plan in Perplexity session 8e219650. Summary:
Phase0 P0 inventory/contain I_V1_MODE=off|shadow|enforced, unverified I unknown
Phase1 P0 Yahoo transport gate durable, Retry-After, bars priority, kill switch
Phase2 P0 PIT stream aggregation parity reference reducer
Phase3 P1 decouple holdings from bars
Phase4 P1 SEC TTL by cache class immutable/mutable
Phase5 P1 I v1 evaluator H1>=20 delta>=max(5,ceil5%H0) cohort>=95% four outcomes
Phase6 shadow->promote 518/518 ledger gates
Phase7 diagnostics nullable only
Phase8 P2 DF profile, dead cleanup, pyproject, defer HK/crypto

## Implementation status (2026-12-22)
Phase0 contain: I_V1_MODE off|shadow|enforced default shadow, fail-closed.
Phase1 Yahoo gate: bars spacing 0.25s/workers 4/durable 429/kill switch.
Phase2 PIT parity: reference reducer + pit-parity CLI.
Phase3 decouple: aggregate/pin independent of bars (pre-existing, verified).
Phase4 SEC TTL: immutable vs metadata/facts/discovery 24h, stale-on-error.
Phase5 I evaluator: institutional.py + pinned feature + API institutional.
Phase6 shadow ledger: iLedger in summary, i-shadow CLI (promotion not done:
needs 2 quarter pairs + 2 scheduled candidates per Sol gate).
Phase7 diagnostics: nullable ownership/top1, never gate (values None until
a trustworthy denominator source exists; share sums stay unused).
Phase8 cleanup: dead code deleted, pyproject, DF once, HK/crypto deferred.
