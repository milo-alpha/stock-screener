"""Registry-driven chart-pattern evaluation + VCP/cup evaluation."""
from __future__ import annotations
import math
import numpy as np
from .contract import *
from .contract import _df, _mk
from .pivots import atr_wilder, confirmed_pivots
from .vcp import vcp_candidate, breakout_state
from .cup import cup_handle_candidate, inverse_cup_handle, scallop
from .reversal import double, head_shoulders, triple_multiple, rounding, complex_hs_variant
from .continuation import flag, high_tight_flag, pennant
from .triangles_wedges import triangle_channel_rectangle, wedge, broadening, broadening_subtypes
from .channels_ranges import horizontal_sr, tl_sr
from .exotic import pipe, island, diamond, horns, barr, wolfe_wave
from .harmonics import harmonics
from .dedupe import suppress_top_bottom_with_lineage, dedupe_harmonics
from .counting import (COUNTING_CONTRACT_VERSION, canonical_pat_state,
                       counting_spec)

def evaluate_pattern(df, trend_ok, timeframe="daily"):
    """Full per-ticker pattern evaluation. trend_ok: Minervini 1,5,6 all pass.
    Returns pat dict for scan row (pattern may be None)."""
    df = _df(df)
    atr = atr_wilder(df).iloc[-1] if len(df) >= 14 else float("nan")
    base = {"pattern": None, "state": "no_setup", "pivot": None,
            "invalidation": None, "dist_pct": None, "triggered_idx": None,
            "confirmed_idx": None, "confirm_vol_ratio": None,
            "atr14": round(float(atr), 4) if math.isfinite(atr) else None,
            "trend_ok": bool(trend_ok), "version": PATTERN_VERSION,
            "status": "no_setup", "direction": "bullish", "trigger": None,
            "target": None, "quality_score": None, "rr": None}
    min_bars = {"daily": MIN_BARS_PATTERN, "weekly": 40,
                "monthly": 20}.get(timeframe, MIN_BARS_PATTERN)
    base["timeframe"] = timeframe
    if len(df) < min_bars or not np.isfinite(
            df[["high", "low", "close"]].tail(min_bars).to_numpy(dtype=float)).all():
        base["state"] = "insufficient_data"
        base["status"] = "insufficient_data"
        return base
    pivots = confirmed_pivots(df) if timeframe == "daily" \
        else confirmed_pivots(df, left=2, right=2)
    cands = [c for c in (vcp_candidate(df, pivots),
                         cup_handle_candidate(df, pivots)) if c]
    if not cands:
        return base
    scored = []
    for c in cands:
        st = breakout_state(df, c)
        dist = (float(df["close"].iloc[-1]) / c["pivot"] - 1) * 100
        scored.append((c, st, dist))
    # Prefer confirmed/weak state, else nearer pivot distance.
    rank = {"confirmed": 0, "weak_breakout": 1, "candidate": 2,
            "extended": 3, "expired": 4, "invalidated": 5}
    scored.sort(key=lambda t: (rank.get(t[1]["state"], 9), abs(t[2])))
    c, st, dist = scored[0]
    state = st["state"]
    label = None
    if not trend_ok and state in ("candidate", "confirmed", "weak_breakout"):
        state = "similar_not_uptrend"
        label = "結構相似，未處上升趨勢"
    # Canonical state vocabulary owned by counting.py: the engine
    # emits "confirmed", never the panel filter alias
    # "confirmed_breakout" (accepted on input only).
    state = canonical_pat_state(state)
    out = {**base, "pattern": c["pattern"], "state": state, "label": label,
           "pivot": round(c["pivot"], 4),
           "invalidation": round(c["invalidation"], 4),
           "dist_pct": round(dist, 2),
           "triggered_idx": st["triggered_idx"],
           "confirmed_idx": st["confirmed_idx"],
           "confirm_vol_ratio": (round(st["confirm_vol_ratio"], 3)
                                 if st["confirm_vol_ratio"] is not None else None)}
    for k in ("contractions", "cup_depth", "handle_depth"):
        if k in c:
            out[k] = c[k]
    close = float(df["close"].iloc[-1])
    trig_age = (len(df) - 1 - st["triggered_idx"]
                if st["triggered_idx"] is not None else None)
    raw = st["state"]
    if raw == "weak_breakout":
        status5 = "just_breakout"
    elif raw == "extended" or (raw == "confirmed" and dist > 5):
        status5 = "extended"
    elif raw in ("expired", "invalidated"):
        status5 = "expired"
    elif raw == "confirmed":
        status5 = "just_breakout" if (trig_age is not None and trig_age <= 2) \
            else "confirmed"
    else:
        status5 = "forming"
    q, qcomp = quality_score(c.get("fit_error"), c.get("structure"),
                             (len(df) - 1) - c["pivot_confirm_idx"])
    entry = c["pivot"] if status5 == "forming" else close
    out.update(raw_state=raw, status=status5, direction="bullish",
               trend_gate=("pass" if trend_ok else "similar_not_uptrend"),
               trigger=round(c["pivot"], 4),
               target=round(c["target"], 4) if c.get("target") else None,
               quality_score=q, quality_components=qcomp,
               quality_basis="fit_quality_not_probability",
               breakout_age_bars=trig_age,
               rr=risk_reward("bullish", entry, c["invalidation"],
                              c.get("target"), status5))
    return out


def evaluate_chart_patterns(df, trend_ok, timeframe="daily"):
    """All chart patterns; primary = candidate/confirmed nearest trigger
    (invalidated only if nothing else). no_setup vs insufficient distinct."""
    df = _df(df)
    base = {"status": "no_setup", "primary": None, "secondary": [],
            "suppressed": [],
            "counting": counting_spec(visibility="shadow"),
            "version": CHART_PATTERN_VERSION}
    min_bars = {"daily": MIN_BARS_PATTERN, "weekly": 40,
                "monthly": 20}.get(timeframe, MIN_BARS_PATTERN)
    base["timeframe"] = timeframe
    if len(df) < min_bars or not np.isfinite(
            df[["high", "low", "close"]].tail(min_bars)
            .to_numpy(dtype=float)).all():
        base["status"] = "insufficient_data"
        return base
    pivots = confirmed_pivots(df) if timeframe == "daily" \
        else confirmed_pivots(df, left=2, right=2)
    found = [x for x in (double(df, pivots, True), double(df, pivots, False),
                         head_shoulders(df, pivots, False),
                         head_shoulders(df, pivots, True),
                         complex_hs_variant(df, pivots, False),
                         complex_hs_variant(df, pivots, True),
                         flag(df, pivots, True), flag(df, pivots, False),
                         pennant(df, pivots, True), pennant(df, pivots, False),
                         high_tight_flag(df), wedge(df, pivots),
                         broadening(df, pivots), pipe(df), island(df),
                         diamond(df, pivots), wolfe_wave(df, pivots),
                         barr(df, pivots),
                         triple_multiple(df, pivots, True),
                         triple_multiple(df, pivots, False),
                         inverse_cup_handle(df, pivots),
                         scallop(df, True), scallop(df, False),
                         rounding(df, True), rounding(df, False))
             if x]
    found += [x for x in triangle_channel_rectangle(df, pivots) if x]
    found += broadening_subtypes(df, pivots)
    found += horns(df)
    found += dedupe_harmonics(harmonics(df, pivots))
    found += horizontal_sr(df, pivots)
    found += tl_sr(df, pivots)
    # Variant flags: Big M/W on large double top/bottom; complex flag
    # merged onto plain H&S when both fire (complex tile suppressed then).
    names0 = {x["pattern"] for x in found}
    for x in found:
        if x["pattern"] in ("DOUBLE_TOP", "DOUBLE_BOTTOM") \
                and x.get("structure", 0) >= 0.9:
            x["variant"] = "big_m" if x["pattern"] == "DOUBLE_TOP" else "big_w"
        if x["pattern"] == "HEAD_SHOULDERS" and "COMPLEX_HEAD_SHOULDERS" in names0:
            x["variant"] = "complex"
        if x["pattern"] == "INVERSE_HEAD_SHOULDERS" \
                and "COMPLEX_INVERSE_HEAD_SHOULDERS" in names0:
            x["variant"] = "complex"
    if "HEAD_SHOULDERS" in names0:
        found = [x for x in found if x["pattern"] != "COMPLEX_HEAD_SHOULDERS"]
    if "INVERSE_HEAD_SHOULDERS" in names0:
        found = [x for x in found
                 if x["pattern"] != "COMPLEX_INVERSE_HEAD_SHOULDERS"]
    # Top/bottom family suppression: multiple > triple > double, same
    # side. Lineage is kept so count changes vs the v2 chartPat
    # payload are attributable per stock (counting contract).
    found, suppressed = suppress_top_bottom_with_lineage(found)
    # dedupe same pattern keep first
    seen, uniq = set(), []
    for x in found:
        if x["pattern"] not in seen:
            seen.add(x["pattern"]); uniq.append(x)
    for x in uniq:
        x["raw_status"] = x["status"]
        x["label"] = None
        if timeframe == "daily" and not trend_ok and x["direction"] == "bullish" \
                and x["status"] in ("candidate", "confirmed") \
                and x["pattern"] not in ("HORIZONTAL_SUPPORT", "TL_SUPPORT"):
            x["status"] = "similar_not_uptrend"
            x["status_label"] = "結構相似，未處上升趨勢"
            x["label"] = "結構相似，未處上升趨勢"
        x.pop("confirm_idx", None)
    if not uniq:
        base["suppressed"] = suppressed
        return base
    rank = {"confirmed": 0, "candidate": 1, "similar_not_uptrend": 2,
            "invalidated": 3, "expired": 4}
    # expired (stale crossing) ranks below every active pattern
    for x in uniq:
        if x.get("status5") == "expired" and x["status"] == "confirmed":
            x["_rank"] = 4
        else:
            x["_rank"] = rank.get(x["status"], 9)
    uniq.sort(key=lambda x: (x.pop("_rank"),
                             abs(x["dist_pct"]) if x["dist_pct"] is not None else 999))
    return {"status": uniq[0]["status"], "primary": uniq[0],
            "secondary": uniq[1:], "suppressed": suppressed,
            "counting": counting_spec(visibility="shadow"),
            "version": CHART_PATTERN_VERSION,
            "timeframe": timeframe}
