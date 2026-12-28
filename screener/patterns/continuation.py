"""Continuation family: flags, pennant, high-tight flag."""
from __future__ import annotations
import math
import numpy as np
from .contract import _mk, _recent, _fit

def _flag(df, pivots, bullish):
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=60, last_age=30)
    # pole end = most recent extreme pivot; pole start opposite pivot 5-20
    # bars earlier with >=8% move; then >=5 bars consolidation retracing
    # <=50% of pole, bounded by later pivots.
    for j in range(len(p) - 1, -1, -1):
        end = p[j]
        if end[1] != ("H" if bullish else "L"):
            continue
        if not (5 <= (n - 1) - end[0] <= 25):
            continue
        lo_i, hi_i = max(0, end[0] - 20), end[0] - 4
        if hi_i <= lo_i:
            continue
        window = df["low"].iloc[lo_i:hi_i] if bullish else df["high"].iloc[lo_i:hi_i]
        start_price = float(window.min() if bullish else window.max())
        pole = abs(end[2] - start_price)
        if start_price <= 0 or pole / start_price < 0.08:
            continue
        after = p[j + 1:]
        if not after:
            continue
        cons_high = max([end[2]] + [x[2] for x in after if x[1] == "H"])
        cons_low = min([x[2] for x in after if x[1] == "L"] or [close])
        if bullish:
            if cons_low < end[2] - 0.5 * pole:
                continue
            trigger = max(x[2] for x in after if x[1] == "H") \
                if any(x[1] == "H" for x in after) else end[2]
            return _mk("BULL_FLAG", "bullish", trigger, cons_low,
                       trigger + pole, max(x[3] for x in after), n - 1, close, closes=list(df['close'].astype(float)))
        else:
            if cons_high > end[2] + 0.5 * pole:
                continue
            trigger = min(x[2] for x in after if x[1] == "L") \
                if any(x[1] == "L" for x in after) else end[2]
            return _mk("BEAR_FLAG", "bearish", trigger, cons_high,
                       trigger - pole, max(x[3] for x in after), n - 1, close, closes=list(df['close'].astype(float)))
    return None


def _high_tight_flag(df):
    """Neon: >=90% rise within <=40 bars, then 5-20 bar pullback
    10-25% on shrinking volume. Trigger=pullback high."""
    n, close = len(df), float(df["close"].iloc[-1])
    high, low, vol = df["high"], df["low"], df["volume"]
    for peak in range(n - 5, max(n - 21, 5) - 1, -1):
        pullback_len = (n - 1) - peak
        if not 5 <= pullback_len <= 20:
            continue
        peak_price = float(high.iloc[peak])
        if peak_price < float(high.iloc[peak - 4:peak + 5].max()):
            continue
        base = low.iloc[max(0, peak - 40):peak - 4]
        if base.empty or float(base.min()) <= 0:
            continue
        rise = peak_price / float(base.min()) - 1
        if rise < 0.90:
            continue
        after = df.iloc[peak + 1:]
        pull_low = float(after["low"].min())
        depth = 1 - pull_low / peak_price
        if not 0.10 <= depth <= 0.25:
            continue
        pole_vol = vol.iloc[max(0, peak - 10):peak + 1]
        pull_vol = after["volume"]
        if not (pole_vol.notna().all() and pull_vol.notna().all()
                and pull_vol.mean() < pole_vol.mean()):
            continue
        trigger = float(after["high"].max())
        return _mk("HIGH_TIGHT_FLAG", "bullish", trigger, pull_low,
                   trigger + (peak_price - float(base.min())),
                   peak + 3, n - 1, close,
                   {"rise_pct": round(rise * 100, 1),
                    "pullback_depth": round(depth, 4)},
                   closes=list(df["close"].astype(float)))
    return None

flag = _flag


high_tight_flag = _high_tight_flag



def pennant(df, pivots, bullish):
    """Clean-room pennant: sharp pole then small converging consolidation.
    Direction-parameterised; trigger is consolidation boundary, target
    pole measured move, stop opposite boundary."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=70, last_age=30)
    for j in range(len(p) - 1, -1, -1):
        end = p[j]
        if end[1] != ("H" if bullish else "L") or not (5 <= (n - 1) - end[0] <= 25):
            continue
        lo_i, hi_i = max(0, end[0] - 20), end[0] - 4
        if hi_i <= lo_i:
            continue
        window = df["low"].iloc[lo_i:hi_i] if bullish else df["high"].iloc[lo_i:hi_i]
        start = float(window.min() if bullish else window.max())
        pole = abs(end[2] - start)
        if start <= 0 or pole / start < 0.08:
            continue
        after = p[j + 1:]
        highs = [x for x in after if x[1] == "H"]
        lows = [x for x in after if x[1] == "L"]
        if len(highs) < 1 or len(lows) < 1 or len(after) < 3:
            continue
        # converging: later range narrower than initial consolidation range
        first_w = abs(after[0][2] - end[2])
        last_w = abs(highs[-1][2] - lows[-1][2])
        if first_w <= 0 or last_w > 0.85 * first_w:
            continue
        cons_high = max([end[2]] + [x[2] for x in highs])
        cons_low = min([x[2] for x in lows] + [close])
        if bullish:
            if cons_low < end[2] - 0.5 * pole:
                continue
            trigger = highs[-1][2]
            return _mk("BULL_PENNANT", "bullish", trigger, cons_low,
                       trigger + pole, max(x[3] for x in after), n - 1, close,
                       {"fit_error": min(0.09, last_w / first_w * 0.05),
                        "structure": min(1.0, pole / start / 0.20)},
                       closes=list(df["close"].astype(float)))
        if cons_high > end[2] + 0.5 * pole:
            continue
        trigger = lows[-1][2]
        return _mk("BEAR_PENNANT", "bearish", trigger, cons_high,
                   trigger - pole, max(x[3] for x in after), n - 1, close,
                   {"fit_error": min(0.09, last_w / first_w * 0.05),
                    "structure": min(1.0, pole / start / 0.20)},
                   closes=list(df["close"].astype(float)))
    return None
