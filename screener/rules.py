"""Core Phase 1 rules per FSD v3.3.2. Pure functions, three-state logic."""
from __future__ import annotations
from math import floor, isfinite

PASS, FAIL, UNKNOWN, NA = "pass", "fail", "unknown", "not_applicable"
RULE_VERSIONS = {"rs": "muse.rs.v1", "minervini": "muse.minervini.v1",
                 "can_slim": "muse.can_slim.v1", "s_mode": "base_high"}


def rule(status, observed=None, threshold=None, reason=None):
    return {"status": status, "observed": observed, "threshold": threshold, "reason": reason}


def aggregate(rules: dict, mode: str = "ALL") -> str:
    """Remove not_applicable first; zero remaining -> not_applicable. unknown never removed."""
    states = [r["status"] for r in rules.values() if r["status"] != NA]
    if not states:
        return NA
    if mode == "ALL":
        if FAIL in states: return FAIL
        return PASS if all(s == PASS for s in states) else UNKNOWN
    if PASS in states: return PASS
    return FAIL if all(s == FAIL for s in states) else UNKNOWN


def summarize(rules: dict) -> dict:
    states = [r["status"] for r in rules.values()]
    return {"status": aggregate(rules), "rules": rules,
            "passed_count": states.count(PASS), "unknown_count": states.count(UNKNOWN),
            "failed_count": states.count(FAIL)}


def _num(x):
    return x is not None and isinstance(x, (int, float)) and isfinite(float(x))


def threshold_rule(x, minimum):
    if not _num(x):
        return rule(UNKNOWN, x, f">={minimum}", "missing_value")
    return rule(PASS if x >= minimum else FAIL, float(x), f">={minimum}")


# ---------------------------------------------------------------- Muse RS
def rs_raw_from_closes(closes) -> float | None:
    """253 closes -> 4 non-overlapping 63d returns weighted 40/20/20/20."""
    if closes is None or len(closes) < 253:
        return None
    c = [float(x) for x in closes[-253:]]
    if not all(isfinite(x) and x > 0 for x in c):
        return None
    idx = [252, 189, 126, 63, 0]
    rets = [c[idx[i]] / c[idx[i + 1]] - 1 for i in range(4)]
    return 0.4 * rets[0] + 0.2 * rets[1] + 0.2 * rets[2] + 0.2 * rets[3]


def muse_rs(universe, closes_map, liquidity_map=None, stale_set=None,
            min_publish=100, min_coverage=0.80, liquidity_gate=10_000_000,
            universe_size=None):
    """U/T/R per FSD §2 v3.3.1.
    universe: list of tickers scanned (U). closes_map: ticker -> closes.
    liquidity_map: ticker -> 20d avg dollar volume or None (unknown).
    stale_set: tickers whose last bar is stale (stay in T, not R).
    Proven illiquid or proven <253 closes -> excluded from T.
    Liquidity unknown -> stays in T, not in R.
    universe_size: full universe denominator when `universe` is a
    limited/partial scan. The publish guard then also requires
    |R|/universe_size >= min_coverage -- a --limit scan must not
    publish ratings ranked in a truncated pool as if they were
    ranked in the full universe (coverage_T alone would pass).
    """
    liquidity_map = liquidity_map or {}
    stale_set = stale_set or set()
    U = list(universe)
    T, R, exclusions = [], {}, {}
    for t in U:
        closes = closes_map.get(t)
        if closes is not None and len(closes) < 253:
            exclusions[t] = "insufficient_history"; continue
        liq = liquidity_map.get(t)
        if _num(liq) and liq < liquidity_gate:
            exclusions[t] = "illiquid"; continue
        T.append(t)
        if closes is None:
            exclusions[t] = "missing_prices"; continue
        if t in stale_set:
            exclusions[t] = "stale_series"; continue
        if not _num(liq):
            exclusions[t] = "liquidity_unknown"; continue
        raw = rs_raw_from_closes(closes)
        if raw is None:
            exclusions[t] = "invalid_prices"; continue
        R[t] = raw
    full = max(int(universe_size or 0), len(U))
    counts = {"universeSize": full, "scannedSize": len(U),
              "rsCoverageDenominator": len(T), "rsEligible": len(R)}
    coverage = len(R) / len(T) if T else 0.0
    coverage_u = len(R) / full if full else 0.0
    # Full scan: T-denominator gate only (proven illiquid/short
    # history legitimately leaves T). Partial scan: the missing
    # names are not proven anything, so they stay in the guard
    # denominator via coverage_U.
    if len(R) < min_publish or coverage < min_coverage \
            or (full > len(U) and coverage_u < min_coverage):
        return {"status": "insufficient_coverage", "ratings": {}, "counts": counts,
                "coverage_T": coverage, "coverage_U": coverage_u,
                "exclusions": exclusions}
    # average-rank percentile (ascending)
    items = sorted(R.items(), key=lambda kv: kv[1])
    n = len(items)
    ratings = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        avg_rank = (i + j) / 2 + 1  # 1-based average rank
        pct = (avg_rank - 1) / (n - 1) if n > 1 else 1.0
        for k in range(i, j + 1):
            sym, raw = items[k]
            ratings[sym] = {"raw": raw, "percentile": 100 * pct,
                            "rating": floor(1 + 98 * pct + 0.5)}
        i = j + 1
    return {"status": "ok", "ratings": ratings, "counts": counts,
            "coverage_T": coverage, "coverage_U": coverage_u,
            "exclusions": exclusions}


# ---------------------------------------------------------------- Minervini
def _window_ok(vals, need):
    if vals is None or len(vals) < need:
        return False
    w = vals[-need:]
    return all(_num(x) and x > 0 for x in w)


def _sma(vals, n):
    return sum(vals[-n:]) / n


def minervini(bars, rs_rating, slope_sessions=20, min_rs=70):
    """bars: dict with close/high/low lists oldest..newest. Per-item windows §16.7."""
    c, h, l = bars.get("close") or [], bars.get("high") or [], bars.get("low") or []
    keys = ["price_above_150_200", "ma150_above_200", "ma200_rising",
            "ma50_above_150_200", "price_above_50", "above_52w_low",
            "near_52w_high", "relative_strength"]
    rules = {k: rule(UNKNOWN, reason="insufficient_data") for k in keys}
    rules["relative_strength"] = threshold_rule(rs_rating, min_rs)
    if rs_rating is None:
        rules["relative_strength"]["reason"] = "rs_not_published_or_unranked"
    p = c[-1] if c and _num(c[-1]) else None
    if p is not None and _window_ok(c, 200):
        m150, m200 = _sma(c, 150), _sma(c, 200)
        rules["price_above_150_200"] = rule(PASS if p > max(m150, m200) else FAIL, p, max(m150, m200))
        rules["ma150_above_200"] = rule(PASS if m150 > m200 else FAIL, m150, m200)
        m50 = _sma(c, 50)
        rules["ma50_above_150_200"] = rule(PASS if m50 > max(m150, m200) else FAIL, m50, max(m150, m200))
    need3 = 200 + slope_sessions
    if _window_ok(c, need3):
        m200, past = _sma(c, 200), sum(c[-need3:-slope_sessions]) / 200
        rules["ma200_rising"] = rule(PASS if m200 > past else FAIL, m200, past)
    if p is not None and _window_ok(c, 50):
        m50 = _sma(c, 50)
        rules["price_above_50"] = rule(PASS if p > m50 else FAIL, p, m50)
    if p is not None and _window_ok(l, 252):
        low52 = min(l[-252:])
        rules["above_52w_low"] = threshold_rule(p / low52 - 1, 0.30)
    if p is not None and _window_ok(h, 252):
        high52 = max(h[-252:])
        rules["near_52w_high"] = threshold_rule(p / high52, 0.75)
    return summarize(rules)


# ---------------------------------------------------------------- S: base_high
def base_high(bars, min_volume_ratio=1.4):
    """B(t)=close(t)>max close(t-50..t-1); pass iff B(t) and not B(t-1) and vol ratio>=1.4.
    Volume ratio vs prior 50 complete days (excl today). Needs >=52 bars."""
    c, v = bars.get("close") or [], bars.get("volume") or []
    if len(c) < 52 or not all(_num(x) and x > 0 for x in c[-52:]):
        return rule(UNKNOWN, reason="insufficient_data")
    H_t = max(c[-51:-1]); B_t = c[-1] > H_t
    H_prev = max(c[-52:-2]); B_prev = c[-2] > H_prev
    obs = {"pivot_H_t": H_t, "close": c[-1], "B_t": B_t, "B_t_1": B_prev, "s_mode": "base_high"}
    if not (B_t and not B_prev):
        obs["volume_ratio"] = None
        return rule(FAIL, obs, "first_breakout_and_vol>=1.4",
                    "not_first_breakout" if B_t else "no_breakout")
    if len(v) < 51 or not _num(v[-1]) or not all(_num(x) and x >= 0 for x in v[-51:-1]):
        obs["volume_ratio"] = None
        return rule(UNKNOWN, obs, "vol>=1.4", "volume_unavailable")
    base = sum(v[-51:-1]) / 50
    if base <= 0:
        obs["volume_ratio"] = None
        return rule(UNKNOWN, obs, "vol>=1.4", "volume_unavailable")
    ratio = v[-1] / base
    obs["volume_ratio"] = ratio
    return rule(PASS if ratio >= min_volume_ratio else FAIL, obs, "vol>=1.4")


def new_high(bars):
    """close > max high of prior 252 bars. Returns True/False/None."""
    c, h = bars.get("close") or [], bars.get("high") or []
    if not c or not _num(c[-1]) or len(h) < 253 or not all(_num(x) and x > 0 for x in h[-253:-1]):
        return None
    return c[-1] > max(h[-253:-1])


def market_proxy(bench_closes):
    """M local proxy: close > SMA50 > SMA200. True/False/None."""
    c = bench_closes or []
    if not _window_ok(c, 200):
        return None
    return c[-1] > _sma(c, 50) > _sma(c, 200)


# ---------------------------------------------------------------- CAN SLIM
def can_slim(*, c_eps_growth, c_reason, a_result, a_reason, is_new_high, catalyst,
             s_rule, rs_rating, market_ok, min_eps_growth=0.25, min_rs=80,
             i_result=None):
    """c_eps_growth: float|None. a_result: True/False/None.
    is_new_high/catalyst/market_ok: True/False/None.
    i_result: I v1 evaluator dict (institutional.evaluate_i) or None.
    None (shadow/off, not promoted) -> I unknown/non-blocking;
    an enforced dict drives I pass/fail/unknown/not_applicable."""
    rules = {}
    rules["C"] = threshold_rule(c_eps_growth, min_eps_growth)
    if c_eps_growth is None:
        rules["C"]["reason"] = c_reason or "missing_eps"
    rules["A"] = rule(UNKNOWN if a_result is None else (PASS if a_result else FAIL),
                      reason=a_reason if a_result is None else None)
    # N: OR logic; catalyst source unverified in Phase 1 -> catalyst=None
    if is_new_high is True or catalyst is True:
        n_status = PASS
    elif is_new_high is False and catalyst is False:
        n_status = FAIL
    else:
        n_status = UNKNOWN
    rules["N"] = rule(n_status, {"new_high": is_new_high, "verified_catalyst": catalyst},
                      reason="catalyst_source_unverified" if n_status == UNKNOWN else None)
    rules["S"] = s_rule
    rules["L"] = threshold_rule(rs_rating, min_rs)
    if rs_rating is None:
        rules["L"]["reason"] = "rs_not_published_or_unranked"
    if isinstance(i_result, dict) and i_result.get("outcome") in (
            PASS, FAIL, UNKNOWN, NA):
        rules["I"] = rule(i_result["outcome"],
                          {k: i_result.get(k) for k in
                           ("h0", "h1", "delta", "requiredGain", "version")},
                          "H1>=20 and gain>=max(5,ceil(5% H0))",
                          i_result.get("reason"))
    else:
        rules["I"] = rule(UNKNOWN, reason="i_v1_not_promoted_shadow")
    rules["M"] = rule(UNKNOWN if market_ok is None else (PASS if market_ok else FAIL),
                      {"proxy": "SPX close>SMA50>SMA200 (local proxy, not IBD market confirmation)"},
                      reason="benchmark_missing" if market_ok is None else None)
    out = summarize(rules)
    out["label"] = can_slim_label(rules)
    out["group"] = grouping(rules)
    return out


def can_slim_label(rules: dict) -> str:
    enabled = {k: v for k, v in rules.items() if k != "I"}
    unknown_keys = [k for k, v in rules.items() if v["status"] == UNKNOWN]
    states = [v["status"] for v in rules.values() if v["status"] != NA]
    if states and all(s == PASS for s in states):
        return "完整通過"
    if any(v["status"] == FAIL for v in rules.values()):
        return "不符合"
    if all(v["status"] == PASS for v in enabled.values()):
        return "可評估項全通過；I 待補"
    return "待補證據：" + "、".join(unknown_keys) if unknown_keys \
        else "待補證據"


CAN_SLIM_LETTERS = tuple("CANSLIM")


def normalize_can_slim_statuses(statuses: dict) -> dict:
    """Canonical {letter: status} for all seven letters.

    Missing/invalid letters are unknown, never silently dropped:
    dropping a missing I would let six passes aggregate to a
    complete pass. not_applicable is preserved (aggregate removes
    it); consumers must NOT coerce it to unknown -- that was the
    engine/TS parity divergence pinned by the golden vectors in
    tests/fixtures/can_slim_golden.json.
    """
    out = {}
    for k in CAN_SLIM_LETTERS:
        v = (statuses or {}).get(k)
        out[k] = v if v in (PASS, FAIL, UNKNOWN, NA) else UNKNOWN
    return out


def relabel_can_slim(statuses: dict) -> dict:
    """Recompute status/label/group from a {letter: status} dict.

    Used when pinned I (enforced) replaces the scan-time I unknown:
    label/group must follow the enforced outcome, never lag it.
    This is the single canonical derivation; the panel must render
    the engine-emitted final I/status/label/group, not recompute
    its own gate in TS.
    """
    rules = {k: rule(v) for k, v in
             normalize_can_slim_statuses(statuses).items()}
    return {"status": aggregate(rules),
            "label": can_slim_label(rules),
            "group": grouping(rules)}


def apply_i_outcome(can_slim_row: dict, i_outcome, i_reason=None) -> dict:
    """Emit final I/status/label/group on a scan row's can_slim dict.

    Mutates and returns the row dict: rules.I, rule_reasons.I and
    the derived status/label/group move together, and iFinal marks
    that the derivation is final (vs the scan-time placeholder).
    """
    if i_outcome not in (PASS, FAIL, UNKNOWN, NA):
        i_outcome, i_reason = UNKNOWN, i_reason or "i_outcome_invalid"
    rules = normalize_can_slim_statuses(can_slim_row.get("rules"))
    rules["I"] = i_outcome
    can_slim_row["rules"] = rules
    reasons = dict(can_slim_row.get("rule_reasons") or {})
    if i_reason:
        reasons["I"] = i_reason
    else:
        reasons.pop("I", None)
    can_slim_row["rule_reasons"] = reasons
    can_slim_row.update(relabel_can_slim(rules))
    can_slim_row["iFinal"] = True
    return can_slim_row


def can_slim_counts(rows) -> dict:
    """Report-level CAN SLIM counts derived from final row states.

    One definition for scan, publish-finalize and golden vectors:
    completePass = status pass (all applicable letters pass, I
    included); evaluable = every letter conclusive (pass/fail/NA);
    phaseEvaluable = the six non-I letters conclusive (legacy
    pre-I-final denominator, kept labelled as such).
    """
    def statuses(r):
        return normalize_can_slim_statuses(
            (r.get("can_slim") or {}).get("rules"))
    sts = [statuses(r) for r in rows]
    return {
        "completePass": sum(
            1 for r, s in zip(rows, sts)
            if ((r.get("can_slim") or {}).get("status")
                or relabel_can_slim(s)["status"]) == PASS),
        "evaluable": sum(
            1 for s in sts
            if all(v in (PASS, FAIL, NA) for v in s.values())),
        "phaseEvaluable": sum(
            1 for s in sts
            if all(s[k] in (PASS, FAIL) for k in s if k != "I")),
        "evaluableCompletePass": sum(
            1 for r in rows
            if (r.get("can_slim") or {}).get("label")
            == "可評估項全通過；I 待補"),
        "unknownCounts": {
            k: sum(1 for s in sts if s[k] == UNKNOWN)
            for k in CAN_SLIM_LETTERS},
        "iFinal": all((r.get("can_slim") or {}).get("iFinal")
                      for r in rows) if rows else False,
    }


def grouping(rules: dict) -> str:
    """完整通過 / 待補證據 / 不符合. 完整通過 needs I pass (enforced v1)."""
    states = [r["status"] for r in rules.values() if r["status"] != NA]
    if states and all(s == PASS for s in states):
        return "完整通過"
    if FAIL in states:
        return "不符合"
    return "待補證據"


def phase_evaluable_complete(rules: dict) -> bool:
    """Six enabled items all pass/fail (conclusive)."""
    return all(rules[k]["status"] in (PASS, FAIL) for k in rules if k != "I")
