"""VCP (Minervini) + breakout state; own validation track."""
from __future__ import annotations
import numpy as np
import pandas as pd
from .contract import _df, MIN_BARS_BREAKOUT, _vol_ratio

def _vol_dry(df):
    """Last 10 bars ex-trigger vs prior 40: mean <= 0.85x. None if unavailable."""
    v = df["volume"]
    recent, base = v.iloc[-11:-1], v.iloc[-51:-11]
    if len(recent) < 10 or len(base) < 40:
        return None
    if not (recent.notna().all() and base.notna().all()) or base.mean() <= 0:
        return None
    return bool(recent.mean() <= 0.85 * base.mean())


def vcp_candidate(df, pivots, max_age=80, min_first_depth=0.03,
                  min_high_retention=0.85, max_last_low_age=25):
    """2-3 HL contractions, depths shrinking (each <=0.8x prev and < prev,
    each <=40%, last <=10%), volume dry-up. Pivot = last contraction high.

    Neon decision A + polish (2026-12-15): first contraction must be at
    least min_first_depth (3% provisional, pending forward validation over
    30 events) to reject pivot noise such as PTC 1.03%->0.53%; last high
    must retain >=85% of first high (no steep descending highs); last low
    must be <=25 bars old (setup still live). Depths are fractions."""
    df = _df(df)
    p = [x for x in pivots if x[0] >= len(df) - max_age]
    if p and p[-1][1] == "H":
        p = p[:-1]
    for count in (3, 2):
        legs = p[-2 * count:]
        if len(legs) != 2 * count or "".join(x[1] for x in legs) != "HL" * count:
            continue
        highs, lows = legs[::2], legs[1::2]
        depths = [1 - lo[2] / hi[2] for hi, lo in zip(highs, lows)]
        if not all(0 < d <= 0.40 for d in depths):
            continue
        if not all(b < a and b <= 0.8 * a for a, b in zip(depths, depths[1:])):
            continue
        if depths[-1] > 0.10:
            continue
        if depths[0] < min_first_depth:
            continue
        if highs[-1][2] < min_high_retention * highs[0][2]:
            continue
        if (len(df) - 1) - lows[-1][0] > max_last_low_age:
            continue
        dry = _vol_dry(df)
        if dry is not True:
            continue
        return {"pattern": "VCP", "pivot": highs[-1][2],
                "invalidation": lows[-1][2],
                "target": highs[-1][2] + (highs[0][2] - lows[0][2]),
                "fit_error": float(np.mean([abs(b / a - 0.6)
                                            for a, b in zip(depths, depths[1:])]))
                if len(depths) > 1 else 0.05,
                "structure": min(1.0, depths[0] / 0.20),
                "contractions": [round(d, 4) for d in depths],
                "pivot_idx": highs[-1][0],
                "pivot_confirm_idx": max(x[3] for x in legs),
                "vol_dry_up": True}
    return None


def breakout_state(df, setup, min_vol_ratio=1.4, extended_pct=5.0):
    """State machine evaluated at last bar. Returns dict with state and
    triggered_idx/confirmed_idx/confirm_vol_ratio (indices or None)."""
    df = _df(df)
    out = {"state": "candidate", "triggered_idx": None,
           "confirmed_idx": None, "confirm_vol_ratio": None}
    if setup is None:
        out["state"] = "no_setup"
        return out
    if len(df) < MIN_BARS_BREAKOUT:
        out["state"] = "insufficient_data"
        return out
    pivot, inv = setup["pivot"], setup["invalidation"]
    last = len(df) - 1
    close = float(df["close"].iloc[last])
    if close <= inv:
        out["state"] = "invalidated"
        return out
    # First close above pivot strictly after pivot confirmation bar.
    # Invalidation is monotonic pre-trigger too: closing through
    # invalidation before any trigger kills the setup even if price
    # later recovers through the pivot (previously the loop just
    # stopped scanning and the recovered close read candidate /
    # extended, resurrecting a dead setup).
    trig = None
    for i in range(setup["pivot_confirm_idx"] + 1, len(df)):
        if float(df["close"].iloc[i]) <= inv:
            out["state"] = "invalidated"
            return out
        if float(df["close"].iloc[i]) > pivot:
            trig = i
            break
    if trig is None:
        dist = (close / pivot - 1) * 100
        out["state"] = "extended" if dist > extended_pct else "candidate"
        return out
    out["triggered_idx"] = trig
    # Invalidation on ANY bar after the trigger kills the breakout,
    # even if price later recovered above invalidation by the last
    # bar (previously only the last close and the 3-bar weak window
    # were checked, so a volume-confirmed trigger stayed
    # "confirmed" through a mid-window invalidation).
    for i in range(trig + 1, len(df)):
        if float(df["close"].iloc[i]) <= inv:
            out["state"] = "invalidated"
            return out
    ratio_trig = _vol_ratio(df, trig)
    if ratio_trig is not None and ratio_trig >= min_vol_ratio:
        # Confirmed on trigger day; still valid unless invalidated (checked)
        # or stale beyond recent window handled by caller labelling.
        out.update(state="confirmed", confirmed_idx=trig,
                   confirm_vol_ratio=ratio_trig)
        return out
    # Weak breakout: upgrade within 3 bars after trigger if close holds
    # pivot and volume confirms.
    for i in range(trig + 1, min(trig + 4, len(df))):
        ci = float(df["close"].iloc[i])
        if ci <= inv:
            out["state"] = "invalidated"
            return out
        r = _vol_ratio(df, i)
        if ci >= pivot and r is not None and r >= min_vol_ratio:
            out.update(state="confirmed", confirmed_idx=i, confirm_vol_ratio=r)
            return out
    if last - trig > 3:
        out["state"] = "expired"
    elif last == trig:
        out["state"] = "weak_breakout"
        out["confirm_vol_ratio"] = ratio_trig
    else:
        out["state"] = "weak_breakout" if close >= pivot else "candidate"
        out["confirm_vol_ratio"] = ratio_trig
    return out
