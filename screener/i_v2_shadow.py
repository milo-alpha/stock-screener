"""CAN SLIM I v2 candidate -- SHADOW ONLY, never gates.

Candidate (frozen here and in docs/i-v2-preregistration.md
before outcomes were inspected; thresholds are v1's, untuned):

  i.broadening_persistence.v2
  Pass iff v1-formula broadening (H1 >= 20 panel holders and
  H1-H0 >= max(5, ceil(5% of H0))) holds in BOTH of two
  adjacent quarter pairs. Fail iff evaluable in both pairs and
  not broadening in both. Unknown iff no/multiple CUSIP, CUSIP
  absent from the aggregate, or panel < 100 managers.

Inputs: pinned ownership_holdings_agg only. Yahoo and N-CEN/ADV
are NOT inputs. No mandate labels are used (none exist; the
active-broadening example in the preregistration remains
blocked on prospectus-lane mandate evidence, coverage 0).

Honest limits: the aggregate is universe-CUSIP-scoped (panel =
managers holding any universe CUSIP in both periods, not the
v1 market-wide comparable panel) and materialized at a single
cutoff (2026-11-30) for all periods, so these are shadow
diagnostic slices, NOT preregistration evaluation pairs
(point-in-time cutoffs per pair are not available). Promotion
gate: not met; scheduled candidates: 0; enforcement: none.
I v1 is byte-unchanged and remains the sole gating definition.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict

CANDIDATE_ID = "i.broadening_persistence.v2"
MIN_MANAGERS = 20      # v1 threshold, unchanged
MIN_GAIN = 5           # v1 threshold, unchanged
MIN_PANEL = 100
PERIODS = ("2025-12-31", "2026-03-31", "2026-06-30",
           "2026-09-30")
SLICES = (("2025-12-31", "2026-03-31", "2026-06-30"),
          ("2026-03-31", "2026-06-30", "2026-09-30"))


def _required_gain(h0):
    return max(MIN_GAIN, -(-int(h0) * 5 // 100))


def broadening(h0, h1):
    return h1 >= MIN_MANAGERS and (h1 - h0) >= _required_gain(h0)


def evaluate_candidate(pair_counts):
    """pair_counts: [(h0,h1,panel), (h0,h1,panel)] or Nones."""
    if any(c is None for c in pair_counts):
        return "unknown", "cusip_not_in_aggregate"
    if any(panel < MIN_PANEL for _h0, _h1, panel in pair_counts):
        return "unknown", "panel_too_small"
    flags = [broadening(h0, h1) for h0, h1, _p in pair_counts]
    if all(flags):
        return "pass", None
    return "fail", ("broadening_in_one_pair_only" if any(flags)
                    else "broadening_in_neither_pair")


def _load_agg(conn):
    """{period: {cusip: set(managers)}}, {period: set(managers)}"""
    by_period = {}
    managers = {}
    for period in PERIODS:
        cusip_managers = defaultdict(set)
        all_managers = set()
        for cusip, manager in conn.execute(
                "SELECT cusip,manager_cik FROM "
                "ownership_holdings_agg WHERE period_of_report=?",
                (period,)):
            cusip_managers[cusip].add(manager)
            all_managers.add(manager)
        by_period[period] = dict(cusip_managers)
        managers[period] = all_managers
    return by_period, managers


def _pair_counts(by_period, managers, cusip, prior, current):
    panel = managers[prior] & managers[current]
    prior_holders = by_period[prior].get(cusip)
    current_holders = by_period[current].get(cusip)
    if prior_holders is None and current_holders is None:
        return None
    h0 = len((prior_holders or set()) & panel)
    h1 = len((current_holders or set()) & panel)
    return h0, h1, len(panel)


def compute_v2_shadow(conn, clock, store=True):
    # Universe = pinned I v1 ledger symbols (518), not the raw
    # registry (which carries extra historical tickers).
    universe = [(r[0], r[1]) for r in conn.execute(
        "SELECT security_id,symbol FROM i_shadow_results WHERE "
        "run_id=(SELECT run_id FROM i_shadow_runs ORDER BY "
        "period_of_report DESC,cutoff_at DESC,computed_at DESC "
        "LIMIT 1) ORDER BY symbol")]
    if not universe:
        universe = [(r[0], r[1]) for r in conn.execute(
            "SELECT s.security_id,i.id_value FROM securities s "
            "JOIN security_identifiers i ON "
            "i.security_id=s.security_id AND i.id_type='ticker' "
            "AND i.valid_to IS NULL ORDER BY i.id_value")]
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
                outcome, reason = "unknown", "no_cusip_mapping"
                counts = [None, None]
            elif len(cusips) > 1:
                outcome, reason = ("unknown",
                                   "multiple_cusips_not_unioned")
                counts = [None, None]
            else:
                counts = [_pair_counts(by_period, managers,
                                       cusips[0], p, c)
                          for p, c in pairs]
                outcome, reason = evaluate_candidate(counts)
            rows.append({
                "securityId": sec_id, "symbol": symbol,
                "outcome": outcome, "reason": reason,
                "pairCounts": [list(c) if c else None
                               for c in counts]})
        ledger = Counter(r["outcome"] for r in rows)
        slices_out.append({
            "periods": list(slice_periods),
            "pairs": [list(p) for p in pairs],
            "ledger": {"pass": ledger.get("pass", 0),
                       "fail": ledger.get("fail", 0),
                       "unknown": ledger.get("unknown", 0),
                       "total": len(rows),
                       "reconciles": sum(ledger.values())
                       == len(rows)},
            "unknownReasons": dict(Counter(
                r["reason"] for r in rows
                if r["outcome"] == "unknown")),
            "failReasons": dict(Counter(
                r["reason"] for r in rows
                if r["outcome"] == "fail")),
        })
        latest_rows = rows
    migration = Counter()
    flips = []
    for r in latest_rows:
        v1_outcome = v1.get(r["symbol"], "unknown")
        migration[(v1_outcome, r["outcome"])] += 1
        if v1_outcome != r["outcome"]:
            cause = {
                ("pass", "fail"):
                    "persistence_requirement_not_met_in_both_pairs",
                ("unknown", "pass"):
                    "v1_evidence_gate_unknown_but_shadow_pairs_"
                    "evaluable_universe_panel_scope",
                ("fail", "unknown"):
                    "shadow_cusip_scope_unknown",
                ("pass", "unknown"):
                    "shadow_cusip_scope_unknown",
            }.get((v1_outcome, r["outcome"]),
                  "persistence_requirement_and_universe_panel_scope")
            flips.append({
                "symbol": r["symbol"], "v1": v1_outcome,
                "v2Shadow": r["outcome"], "reason": r["reason"],
                "cause": cause})
    summary = {
        "status": "ok", "candidateId": CANDIDATE_ID,
        "shadowOnly": True, "gatesCanSlimI": False,
        "enforced": False, "promotionGateMet": False,
        "scheduledCandidates": 0,
        "formula": ("broadening (H1>=20, gain>=max(5,ceil(5% "
                    "H0))) in both adjacent pairs; v1 thresholds "
                    "unchanged, no outcome tuning"),
        "inputs": ("ownership_holdings_agg only; Yahoo and "
                   "N-CEN/ADV are not inputs; no mandate labels"),
        "panelScope": ("managers holding any universe CUSIP in "
                       "both periods (universe-scoped; differs "
                       "from v1 market-wide comparable panel)"),
        "cutoffAtEpoch": cutoff,
        "pitLimit": ("single aggregate cutoff for all periods; "
                     "shadow diagnostic slices, not "
                     "preregistration evaluation pairs"),
        "slices": slices_out,
        "v1LedgerLatestPair": dict(Counter(v1.values())),
        "migrationV1ToV2ShadowLatestSlice": {
            f"{a}->{b}": n for (a, b), n in sorted(
                migration.items())},
        "flips": flips,
        "killCriteriaCheck": {
            "unknownRateLatest": (
                slices_out[-1]["ledger"]["unknown"]
                / max(slices_out[-1]["ledger"]["total"], 1)),
            "passRateLatest": (
                slices_out[-1]["ledger"]["pass"]
                / max(slices_out[-1]["ledger"]["total"], 1)),
            "note": ("preregistration kill bars: unknown >25%, "
                     "pass outside 5-50% without documented "
                     "cause; reported, not tuned around")},
    }
    if store:
        digest = hashlib.sha256(json.dumps(
            {"candidate": CANDIDATE_ID, "cutoff": cutoff,
             "rows": [[r["securityId"], r["outcome"], r["reason"]]
                      for r in latest_rows]},
            sort_keys=True).encode()).hexdigest()
        run_id = f"iv2shadow-{digest[:16]}"
        summary["runId"] = run_id
        now = clock()
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO i_v2_shadow_runs VALUES "
                "(?,?,?,?,?,?,?,?,?)",
                (run_id, CANDIDATE_ID, SLICES[-1][-1],
                 SLICES[-1][0], cutoff or 0, len(universe),
                 json.dumps(summary, ensure_ascii=False),
                 digest, now))
            summary["alreadyMaterialized"] = cur.rowcount == 0
            if cur.rowcount:
                conn.executemany(
                    "INSERT INTO i_v2_shadow_results VALUES "
                    "(?,?,?,?,?,?,?)",
                    [(run_id, r["securityId"], r["symbol"],
                      v1.get(r["symbol"], "unknown"), r["outcome"],
                      r["reason"],
                      json.dumps({"pairCounts": r["pairCounts"]},
                                 ensure_ascii=False))
                     for r in latest_rows])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return summary
