"""CAN SLIM I v1: public 13F institutional-sponsorship broadening.

Consensus (Sol/Neon, 2026-12-22): ``i.public_13f_broadening.v1``
runs shadow-first. Pass requires, on the same comparable cohort,
H1 >= 20 distinct reporting managers and H1-H0 >= max(5, ceil(5% H0)).
Incomplete/quarantined evidence is ``unknown`` (never coerced to
pass/fail); definitively out-of-scope securities are
``not_applicable``. Ownership-% and top-1 concentration are nullable
diagnostics only -- they never gate I (denominators can be missing,
revised or class-mismatched, and concentration is not failed breadth).

Mode: ``I_V1_MODE=off|shadow|enforced`` (default enforced since
2026-12-22, directed by Karlos: "幫我實裝埋 I"). Provenance: the
Sol promotion gate was NOT met at enforcement (quarter pairs 1/2,
scheduled candidates 0/2) -- enforcement is an operator decision,
not a gate pass, and outputs must label it as such. Shadow/off
remain available via env for rollback. Unknown is never a defect
to eliminate by guessing.
"""
from __future__ import annotations

import math
import os

I_VERSION = "i.public_13f_broadening.v1"
KEY_I = I_VERSION
PASS, FAIL, UNKNOWN, NA = "pass", "fail", "unknown", "not_applicable"
OUTCOMES = (PASS, FAIL, UNKNOWN, NA)
MODES = ("off", "shadow", "enforced")
MIN_MANAGERS = 20
MIN_GAIN = 5
GAIN_FRACTION = 0.05
MIN_COHORT_RESOLUTION = 0.95


def mode_from_env(env=None):
    value = (env or os.environ).get("I_V1_MODE", "enforced").strip().lower()
    return value if value in MODES else "off"  # fail closed


def required_gain(h0):
    """max(5, ceil(5% of H0)) in exact integer arithmetic."""
    return max(MIN_GAIN, -(-int(h0) * 5 // 100))


def _diagnostic(value):
    """Nullable diagnostic: finite number in [0, 1+] kept, else None.

    Ownership ratios can legitimately exceed 1 in raw 13F data
    (outlier filings), so values >1 are kept and flagged by callers,
    never silently clamped; only non-finite/negative become None.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


def evaluate_i(*, h0=None, h1=None, cohort_resolved=None,
               cohort_reference=None, in_scope=True,
               evidence_reason=None, ownership_pct=None,
               top1_pct=None, diagnostics_enabled=True):
    """Evaluate I v1 from comparable-cohort manager counts.

    h0/h1: distinct managers holding the exact security class in the
    prior/current quarter *within the comparable cohort* (None =
    not establishable). cohort_resolved/cohort_reference: managers
    resolved in both quarters vs the fixed reference denominator;
    the >=95% gate uses integer arithmetic (100*resolved >=
    95*reference). in_scope: True/False/None (None = eligibility
    unestablishable -> unknown; False = definitively out of scope
    -> not_applicable). evidence_reason: any unresolved evidence
    problem (mapping, quarantine, artifact, stale...) -> unknown.
    """
    diagnostics = {
        "public_13f_pct_class_shares_outstanding":
            _diagnostic(ownership_pct) if diagnostics_enabled else None,
        "public_13f_top1_pct_reported_shares":
            _diagnostic(top1_pct) if diagnostics_enabled else None,
        "diagnosticsGateI": False,
    }
    delta = (h1 - h0) if (h0 is not None and h1 is not None) else None
    base = {"key": KEY_I, "version": I_VERSION,
            "h0": h0, "h1": h1, "delta": delta,
            "requiredGain": required_gain(h0) if h0 is not None else None,
            "minManagers": MIN_MANAGERS,
            "cohortResolved": cohort_resolved,
            "cohortReference": cohort_reference,
            "diagnostics": diagnostics}
    if in_scope is False:
        return {**base, "outcome": NA, "reason": "out_of_scope"}
    if in_scope is None:
        return {**base, "outcome": UNKNOWN,
                "reason": "eligibility_unestablishable"}
    if evidence_reason:
        return {**base, "outcome": UNKNOWN, "reason": evidence_reason}
    if h0 is None or h1 is None:
        return {**base, "outcome": UNKNOWN,
                "reason": "manager_counts_unavailable"}
    if cohort_resolved is None or cohort_reference is None \
            or cohort_reference <= 0:
        return {**base, "outcome": UNKNOWN,
                "reason": "cohort_resolution_unavailable"}
    if 100 * cohort_resolved < 95 * cohort_reference:
        return {**base, "outcome": UNKNOWN,
                "reason": "cohort_resolution_below_95pct"}
    passed = h1 >= MIN_MANAGERS and delta >= base["requiredGain"]
    return {**base, "outcome": PASS if passed else FAIL,
            "reason": None if passed else (
                "below_min_managers" if h1 < MIN_MANAGERS
                else "broadening_below_threshold")}


def outcome_ledger(outcomes):
    """Release correctness ledger: counts must reconcile to N."""
    outcomes = list(outcomes)
    counts = {o: 0 for o in OUTCOMES}
    for o in outcomes:
        if o not in counts:
            raise ValueError(f"invalid I outcome: {o!r}")
        counts[o] += 1
    total = sum(counts.values())
    return {**counts, "total": total,
            "reconciles": total == len(outcomes)}


def ledger_for_rows(rows, expected=None):
    """Ledger over feature dicts; optionally gate on expected N."""
    outcomes = [r["outcome"] for r in rows]
    counts = {o: outcomes.count(o) for o in OUTCOMES}
    total = sum(counts.values())
    return {**counts, "total": total,
            "expected": expected,
            "reconciles": total == len(rows)
            and (expected is None or total == expected)}


# ------------------------------------------------------------ PIT parity
def effective_accessions_at(filings, cutoff):
    """Reference amendment resolution as knowable at ``cutoff``.

    Independent re-implementation of EdgarArchive semantics for
    parity checking: filings after cutoff are invisible (later
    restatements never rewrite an earlier cutoff), restatement
    replaces, adds_new_holdings supplements, unknown semantics or
    supplement-without-base quarantines the manager-period, 13F-NT
    notices are never an effective empty portfolio.
    filings: dicts with accession/form/filer_cik/period_of_report/
    filed_at/amendment_type. Returns (effective, quarantined,
    notices) keyed by (manager, period).
    """
    by_key = {}
    for f in filings:
        if f["filed_at"] > cutoff:
            continue
        by_key.setdefault((f["filer_cik"], f["period_of_report"]),
                          []).append(f)
    effective, quarantined, notices = {}, [], []
    for key, group in by_key.items():
        group.sort(key=lambda f: (f["filed_at"], f["accession"]))
        state, bad = None, False
        for f in group:
            if f["form"] in ("13F-NT", "13F-NT/A"):
                notices.append(key)
                continue
            if not f["form"].endswith("/A"):
                state = [f["accession"]]
            elif f.get("amendment_type") == "restatement":
                state = [f["accession"]]
            elif f.get("amendment_type") == "adds_new_holdings":
                if state is None:
                    bad = True
                    break
                state = state + [f["accession"]]
            else:
                bad = True
                break
        if bad:
            quarantined.append(key)
        elif state is not None:
            effective[key] = state
    return effective, quarantined, notices


def _qualifying(row):
    return (not row.get("put_call")
            and (row.get("share_type") or "SH") == "SH"
            and (row.get("shares") or 0) > 0
            and bool(row.get("cusip")))


def reference_reduce(holdings, effective):
    """Slow, obviously-correct {cusip: {manager}} from holdings rows
    restricted to effective accessions. Parity oracle."""
    allowed = {a for accs in effective.values() for a in accs}
    out = {}
    for row in holdings:
        if row["accession"] in allowed and _qualifying(row):
            out.setdefault(row["cusip"], set()).add(row["manager_cik"])
    return out


def stream_reduce(holdings, effective):
    """Streaming equivalent: one pass, distinct (cusip, manager)."""
    allowed = {a for accs in effective.values() for a in accs}
    seen, out = set(), {}
    for row in holdings:
        if row["accession"] not in allowed or not _qualifying(row):
            continue
        pair = (row["cusip"], row["manager_cik"])
        if pair in seen:
            continue
        seen.add(pair)
        out.setdefault(row["cusip"], set()).add(row["manager_cik"])
    return out


def pit_parity(filings, holdings, cutoff):
    """Stream vs reference parity at a knowledge cutoff.

    Returns dict with parity bool, per-cusip manager counts from
    both reducers, quarantined/notices, and any mismatches. A
    mismatch is a release blocker for I/replay outputs.
    """
    holdings = list(holdings)
    effective, quarantined, notices = effective_accessions_at(
        filings, cutoff)
    ref = reference_reduce(holdings, effective)
    stream = stream_reduce(iter(holdings), effective)
    mismatches = []
    for cusip in sorted(set(ref) | set(stream)):
        a, b = ref.get(cusip, set()), stream.get(cusip, set())
        if a != b:
            mismatches.append({"cusip": cusip,
                               "reference": sorted(a),
                               "stream": sorted(b)})
    return {"cutoff": cutoff, "parity": not mismatches,
            "cusips": len(set(ref) | set(stream)),
            "mismatches": mismatches,
            "quarantined": [list(k) for k in quarantined],
            "notices": [list(k) for k in notices],
            "effectiveManagers": len(effective)}
