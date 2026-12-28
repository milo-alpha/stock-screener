"""CAN SLIM I v2 primary challenger -- SHADOW ONLY, never gates.

Consensus 2026-12-28 (Sol/Neon): existing
``i.broadening_persistence.v2`` stays frozen in shadow; this is the
sole primary challenger, also shadow only:

  i.broadening_latest_prior_positive.v2c
  Pass iff the LATEST pair passes full v1 broadening
  (H1 >= 20 and gain >= max(5, ceil(5% of H0))) AND the PRIOR
  pair's matched holder gain is strictly > 0. All other
  eligibility / unknown handling is identical to frozen v2
  (no/multiple CUSIP, CUSIP absent from aggregate, or panel
  < 100 managers -> unknown, never coerced).

Rationale from the audited slice: all 52 v1-pass -> v2-fail names
passed the latest pair and failed only the prior magnitude hurdle;
25 had a negative prior gain (reversal) and 27 a positive gain
below the hurdle (accumulation). The challenger separates those
two cases instead of rejecting both. This is a hypothesis to be
evaluated, not a proven improvement: the slice that motivated it
is development evidence and must not be used to tune/promote.

Capped prior hurdles {0,1,2,3,5}% are a preregistered sensitivity
grid, diagnostic only. No cap may be cherry-picked for promotion;
any future enforcement needs the PIT evaluation in
docs/i-v2-preregistration.md, tested rollback and Karlos approval.
I v1 is byte-unchanged and remains the sole gating definition.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict

from .i_v2_shadow import (
    MIN_PANEL, SLICES, _load_agg, _pair_counts, _required_gain,
    broadening, evaluate_candidate)

CHALLENGER_ID = "i.broadening_latest_prior_positive.v2c"
FROZEN_V2_ID = "i.broadening_persistence.v2"
# Preregistered sensitivity grid (prior-pair gain hurdle as % of
# prior holders, ceil, no minimum-5 floor). 0% == challenger
# prior test except gain>=0 admits zero; reported as-is.
SENSITIVITY_CAPS_PCT = (0, 1, 2, 3, 5)


def _unknown(pair_counts):
    if any(c is None for c in pair_counts):
        return "cusip_not_in_aggregate"
    if any(panel < MIN_PANEL for _h0, _h1, panel in pair_counts):
        return "panel_too_small"
    return None


def evaluate_challenger(pair_counts):
    """pair_counts: [(prior h0,h1,panel), (latest h0,h1,panel)]."""
    reason = _unknown(pair_counts)
    if reason:
        return "unknown", reason
    (ph0, ph1, _), (lh0, lh1, _) = pair_counts
    latest_ok = broadening(lh0, lh1)
    prior_gain = ph1 - ph0
    if latest_ok and prior_gain > 0:
        return "pass", None
    if not latest_ok and prior_gain <= 0:
        return "fail", "latest_broadening_and_prior_gain_not_met"
    if not latest_ok:
        return "fail", "latest_broadening_not_met"
    return "fail", "prior_gain_not_positive"


def evaluate_capped(pair_counts, cap_pct):
    """Sensitivity only: latest full broadening + prior gain >=
    ceil(cap_pct% of prior holders). cap 0 admits zero gain."""
    reason = _unknown(pair_counts)
    if reason:
        return "unknown"
    (ph0, ph1, _), (lh0, lh1, _) = pair_counts
    required = -(-int(ph0) * cap_pct // 100)
    if broadening(lh0, lh1) and (ph1 - ph0) >= required:
        return "pass"
    return "fail"


def _sign(gain):
    return "negative" if gain < 0 else "zero" if gain == 0 \
        else "positive"


def _distance_band(gain, required):
    """How far below the prior hurdle, as % of required."""
    if gain >= required:
        return "at_or_above_hurdle"
    shortfall_pct = (required - gain) / required * 100 \
        if required else 100.0
    if shortfall_pct <= 10:
        return "0_10pct_below"
    if shortfall_pct <= 25:
        return "10_25pct_below"
    if shortfall_pct <= 50:
        return "25_50pct_below"
    return "over_50pct_below"


def _holder_band(h):
    if h < 20:
        return "lt20"
    if h < 50:
        return "20_49"
    if h < 150:
        return "50_149"
    if h < 500:
        return "150_499"
    if h < 1500:
        return "500_1499"
    return "1500_plus"


def audit_rows(rows, include_v1_flips=True):
    """Audit one-pair v2 fails and v1-pass->v2-fail flips.

    rows: dicts with symbol, v1, v2, challenger, pairCounts.
    Every cell count reconciles to its parent total. The pinned
    v1 ledger is the LATEST pair only, so v1 flips are only
    meaningful for the latest slice; earlier slices pass
    include_v1_flips=False and report them as null.
    """
    one_pair = [r for r in rows
                if r["v2"] == "fail"
                and r["v2Reason"] == "broadening_in_one_pair_only"]
    split = Counter()
    cells = Counter()
    for r in one_pair:
        (ph0, ph1, _), (lh0, lh1, _) = r["pairCounts"]
        prior_ok = broadening(ph0, ph1)
        latest_ok = broadening(lh0, lh1)
        kind = ("prior_pass_latest_fail" if prior_ok
                else "latest_pass_prior_fail")
        split[kind] += 1
        cells[(kind, _sign(ph1 - ph0),
               _distance_band(ph1 - ph0, _required_gain(ph0)),
               _holder_band(ph0))] += 1
    flips = [r for r in rows
             if r["v1"] == "pass" and r["v2"] == "fail"] \
        if include_v1_flips else []
    flip_sign = Counter()
    flip_cells = Counter()
    flip_challenger = Counter()
    for r in flips:
        (ph0, ph1, _), _latest = r["pairCounts"]
        gain = ph1 - ph0
        flip_sign[_sign(gain)] += 1
        flip_cells[(_sign(gain),
                    _distance_band(gain, _required_gain(ph0)),
                    _holder_band(ph0))] += 1
        flip_challenger[r["challenger"]] += 1

    def cell_list(counter):
        return [{"cell": list(k), "n": n,
                 "sparse": n < 5}
                for k, n in sorted(counter.items())]

    return {
        "onePairFailTotal": len(one_pair),
        "onePairSplit": dict(split),
        "onePairSplitReconciles":
            sum(split.values()) == len(one_pair),
        "onePairCells": cell_list(cells),
        "onePairCellsReconcile":
            sum(cells.values()) == len(one_pair),
        "v1PassV2FailTotal": len(flips) if include_v1_flips
        else None,
        "v1ReferenceNote": ("pinned v1 ledger is latest pair "
                            "only; flips reported for latest "
                            "slice only"),
        "v1PassV2FailPriorGainSign": dict(flip_sign),
        "v1PassV2FailSignReconciles":
            sum(flip_sign.values()) == len(flips),
        "v1PassV2FailCells": cell_list(flip_cells),
        "v1PassV2FailCellsReconcile":
            sum(flip_cells.values()) == len(flips),
        "v1PassV2FailChallengerOutcome": dict(flip_challenger),
        "cellAxes": {
            "onePair": ["kind", "priorGainSign",
                        "priorDistanceToHurdle",
                        "priorHolderBand"],
            "v1PassV2Fail": ["priorGainSign",
                             "priorDistanceToHurdle",
                             "priorHolderBand"],
            "sparseNote": "cells n<5 flagged sparse; no "
                          "statistical claim from sparse cells",
        },
    }


def compute_challenger_shadow(conn, clock, store=True):
    universe = [(r[0], r[1]) for r in conn.execute(
        "SELECT security_id,symbol FROM i_shadow_results WHERE "
        "run_id=(SELECT run_id FROM i_shadow_runs ORDER BY "
        "period_of_report DESC,cutoff_at DESC,computed_at DESC "
        "LIMIT 1) ORDER BY symbol")]
    if not universe:
        raise RuntimeError("no pinned I v1 ledger universe")
    cusips_by_sec = defaultdict(list)
    for sec_id, cusip in conn.execute(
            "SELECT security_id,id_value FROM "
            "security_identifiers WHERE id_type='cusip'"):
        cusips_by_sec[sec_id].append(cusip)
    by_period, managers = _load_agg(conn)
    cutoff_row = conn.execute(
        "SELECT MAX(cutoff_at) FROM ownership_holdings_agg"
    ).fetchone()
    cutoff = cutoff_row[0] if cutoff_row else None
    v1 = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol,outcome FROM i_shadow_results WHERE "
        "run_id=(SELECT run_id FROM i_shadow_runs ORDER BY "
        "period_of_report DESC,cutoff_at DESC,computed_at DESC "
        "LIMIT 1)")}
    slices_out = []
    latest_rows = []
    for slice_periods in SLICES:
        pairs = [(slice_periods[0], slice_periods[1]),
                 (slice_periods[1], slice_periods[2])]
        rows = []
        for sec_id, symbol in universe:
            cusips = cusips_by_sec.get(sec_id, [])
            if not cusips:
                counts = [None, None]
                v2, v2_reason = "unknown", "no_cusip_mapping"
                chal, chal_reason = v2, v2_reason
            elif len(cusips) > 1:
                counts = [None, None]
                v2, v2_reason = ("unknown",
                                 "multiple_cusips_not_unioned")
                chal, chal_reason = v2, v2_reason
            else:
                counts = [_pair_counts(by_period, managers,
                                       cusips[0], p, c)
                          for p, c in pairs]
                v2, v2_reason = evaluate_candidate(counts)
                chal, chal_reason = evaluate_challenger(counts)
            rows.append({
                "securityId": sec_id, "symbol": symbol,
                "v1": v1.get(symbol, "unknown"),
                "v2": v2, "v2Reason": v2_reason,
                "challenger": chal,
                "challengerReason": chal_reason,
                "capped": {str(cap): (
                    evaluate_capped(counts, cap)
                    if counts[0] is not None
                    and counts[1] is not None
                    else "unknown")
                    for cap in SENSITIVITY_CAPS_PCT},
                "pairCounts": [list(c) if c else None
                               for c in counts],
                "pairs": [list(p) for p in pairs],
            })
        ledger = Counter(r["challenger"] for r in rows)
        v2_ledger = Counter(r["v2"] for r in rows)
        sensitivity = []
        for cap in SENSITIVITY_CAPS_PCT:
            c = Counter(r["capped"][str(cap)] for r in rows)
            sensitivity.append({
                "priorCapPct": cap,
                "pass": c.get("pass", 0),
                "fail": c.get("fail", 0),
                "unknown": c.get("unknown", 0),
                "total": len(rows),
                "diagnosticOnly": True,
            })
        slices_out.append({
            "periods": list(slice_periods),
            "pairs": [list(p) for p in pairs],
            "challengerLedger": {
                "pass": ledger.get("pass", 0),
                "fail": ledger.get("fail", 0),
                "unknown": ledger.get("unknown", 0),
                "total": len(rows),
                "reconciles": sum(ledger.values()) == len(rows)},
            "frozenV2Ledger": {
                "pass": v2_ledger.get("pass", 0),
                "fail": v2_ledger.get("fail", 0),
                "unknown": v2_ledger.get("unknown", 0),
                "total": len(rows)},
            "challengerFailReasons": dict(Counter(
                r["challengerReason"] for r in rows
                if r["challenger"] == "fail")),
            "unknownReasons": dict(Counter(
                r["challengerReason"] for r in rows
                if r["challenger"] == "unknown")),
            "sensitivityGrid": sensitivity,
            "sensitivityMonotonicPass": all(
                sensitivity[i]["pass"] >= sensitivity[i + 1]["pass"]
                for i in range(len(sensitivity) - 1)),
            "audit": audit_rows(
                rows,
                include_v1_flips=slice_periods == SLICES[-1]),
        })
        latest_rows = rows
    migration_v1 = Counter((r["v1"], r["challenger"])
                           for r in latest_rows)
    migration_v2 = Counter((r["v2"], r["challenger"])
                           for r in latest_rows)
    summary = {
        "status": "ok",
        "candidateId": CHALLENGER_ID,
        "frozenV2CandidateId": FROZEN_V2_ID,
        "shadowOnly": True, "gatesCanSlimI": False,
        "enforced": False, "promotionGateMet": False,
        "scheduledCandidates": 0,
        "formula": ("latest pair full v1 broadening "
                    "(H1>=20, gain>=max(5,ceil(5% H0))) AND "
                    "prior pair matched gain > 0; unknown "
                    "handling identical to frozen v2"),
        "sensitivityGridCapsPct": list(SENSITIVITY_CAPS_PCT),
        "sensitivityNote": ("preregistered diagnostic only; "
                            "no cap may be cherry-picked for "
                            "promotion"),
        "inputs": ("ownership_holdings_agg only; Yahoo and "
                   "N-CEN/ADV are not inputs; no mandate labels"),
        "panelScope": ("managers holding any universe CUSIP in "
                       "both periods (universe-scoped; differs "
                       "from v1 market-wide comparable panel)"),
        "cutoffAtEpoch": cutoff,
        "pitLimit": ("single aggregate cutoff for all periods; "
                     "shadow diagnostic slices, NOT PIT "
                     "evaluation pairs; motivating slice is "
                     "development evidence"),
        "slices": slices_out,
        "v1LedgerLatestPair": dict(Counter(v1.values())),
        "migrationV1ToChallengerLatestSlice": {
            f"{a}->{b}": n for (a, b), n in sorted(
                migration_v1.items())},
        "migrationFrozenV2ToChallengerLatestSlice": {
            f"{a}->{b}": n for (a, b), n in sorted(
                migration_v2.items())},
        "latestRows": latest_rows,
    }
    if store:
        digest = hashlib.sha256(json.dumps(
            {"candidate": CHALLENGER_ID, "cutoff": cutoff,
             "rows": [[r["securityId"], r["challenger"],
                       r["challengerReason"]]
                      for r in latest_rows]},
            sort_keys=True).encode()).hexdigest()
        run_id = f"iv2chal-{digest[:16]}"
        summary["runId"] = run_id
        now = clock()
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO i_v2_shadow_runs VALUES "
                "(?,?,?,?,?,?,?,?,?)",
                (run_id, CHALLENGER_ID, SLICES[-1][-1],
                 SLICES[-1][0], cutoff or 0, len(universe),
                 json.dumps({k: v for k, v in summary.items()
                             if k != "latestRows"},
                            ensure_ascii=False),
                 digest, now))
            summary["alreadyMaterialized"] = cur.rowcount == 0
            if cur.rowcount:
                conn.executemany(
                    "INSERT INTO i_v2_shadow_results VALUES "
                    "(?,?,?,?,?,?,?)",
                    [(run_id, r["securityId"], r["symbol"],
                      r["v1"], r["challenger"],
                      r["challengerReason"],
                      json.dumps(
                          {"pairCounts": r["pairCounts"],
                           "pairs": r["pairs"],
                           "frozenV2": r["v2"],
                           "frozenV2Reason": r["v2Reason"],
                           "capped": r["capped"]},
                          ensure_ascii=False))
                     for r in latest_rows])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return summary
