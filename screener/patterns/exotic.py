"""Diamond, Wolfe, BARR, horns, pipe, island. Clean-room definitions."""
from __future__ import annotations
import math
import numpy as np
from .contract import _mk, _recent, _fit
from .pivots import atr_wilder

def _pipe(df):
    """Two consecutive long-wick reversal bars, extremes within 0.5 ATR,
    ending within last 5 bars."""
    n, close = len(df), float(df["close"].iloc[-1])
    atr = atr_wilder(df).iloc[-1]
    if not math.isfinite(atr) or atr <= 0:
        return None
    closes = list(df["close"].astype(float))
    for i in range(n - 2, max(n - 7, 0), -1):
        a, b = df.iloc[i], df.iloc[i + 1]
        def wicks(r):
            body = abs(r["close"] - r["open"])
            return (r["high"] - max(r["open"], r["close"]),
                    min(r["open"], r["close"]) - r["low"], body,
                    r["high"] - r["low"])
        ua, la, ba, ra = wicks(a); ub, lb, bb, rb = wicks(b)
        if ra <= 0 or rb <= 0:
            continue
        if la >= 0.6 * ra and lb >= 0.6 * rb and ba <= 0.3 * ra and bb <= 0.3 * rb \
                and abs(a["low"] - b["low"]) <= 0.5 * atr:
            trigger = max(a["high"], b["high"])
            inv = min(a["low"], b["low"])
            return _mk("PIPE_BOTTOM", "bullish", trigger, inv,
                       trigger + (trigger - inv), i + 1, n - 1, close,
                       closes=closes)
        if ua >= 0.6 * ra and ub >= 0.6 * rb and ba <= 0.3 * ra and bb <= 0.3 * rb \
                and abs(a["high"] - b["high"]) <= 0.5 * atr:
            trigger = min(a["low"], b["low"])
            inv = max(a["high"], b["high"])
            return _mk("PIPE_TOP", "bearish", trigger, inv,
                       trigger - (inv - trigger), i + 1, n - 1, close,
                       closes=closes)
    return None


def _island(df):
    """Opposite true gaps isolating <=20 bars. Top: gap up, later gap
    down below island; bottom mirrored."""
    n, close = len(df), float(df["close"].iloc[-1])
    high = df["high"].astype(float); low = df["low"].astype(float)
    atr = atr_wilder(df).iloc[-1]
    min_gap = 0.75 * atr if math.isfinite(atr) and atr > 0 else 0
    closes = list(df["close"].astype(float))
    for k in range(n - 1, max(n - 25, 1), -1):
        # island top ends at k-1, gap down into k
        if low.iloc[k - 1] - high.iloc[k] >= min_gap and min_gap > 0:
            for j in range(k - 1, max(k - 21, 0), -1):
                if low.iloc[j] - high.iloc[j - 1] >= min_gap:
                    trigger = float(high.iloc[j - 1])
                    inv = float(high.iloc[j:k].max())
                    height = inv - trigger
                    return _mk("ISLAND_REVERSAL_TOP", "bearish", trigger,
                               inv, trigger - height, k, n - 1, close,
                               closes=closes)
        if low.iloc[k] - high.iloc[k - 1] >= min_gap and min_gap > 0:
            for j in range(k - 1, max(k - 21, 0), -1):
                if low.iloc[j - 1] - high.iloc[j] >= min_gap:
                    trigger = float(low.iloc[j - 1])
                    inv = float(low.iloc[j:k].min())
                    height = trigger - inv
                    return _mk("ISLAND_REVERSAL_BOTTOM", "bullish", trigger,
                               inv, trigger + height, k, n - 1, close,
                               closes=closes)
    return None

pipe = _pipe


island = _island



def diamond(df, pivots):
    """Diamond top/bottom: broadening then narrowing pivot envelope.
    Prior trend sets direction (rise into it = top/bearish)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=160, last_age=35)
    for j in range(len(p) - 7, -1, -1):
        s = p[j:j + 7]
        if s[-1][0] - s[0][0] < 25 or (n - 1) - s[-1][0] > 20:
            continue
        highs = [x[2] for x in s if x[1] == "H"]
        lows = [x[2] for x in s if x[1] == "L"]
        if len(highs) < 3 or len(lows) < 3:
            continue
        # width expands into middle then contracts
        widths = []
        for a, b in zip(s, s[1:]):
            widths.append(abs(b[2] - a[2]))
        mid = len(widths) // 2
        if not (max(widths[:mid + 1]) > 1.8 * widths[0]
                and widths[-1] < 0.45 * max(widths)
                and widths.index(max(widths)) in (1, 2, 3)):
            continue
        top, bottom = max(highs), min(lows)
        height = top - bottom
        if height / close < 0.12:
            continue
        pre = df["close"].iloc[max(0, s[0][0] - 30):s[0][0] + 1]
        ctx = float(pre.iloc[-1]) / float(pre.iloc[0]) - 1 if len(pre) >= 10 else 0
        closes = list(df["close"].astype(float))
        extra = {"fit_error": 0.04, "structure": min(1.0, height / close / 0.20),
                 "context_trend_pct": round(ctx * 100, 2)}
        if ctx >= 0.08:
            trigger = lows[-1]
            return _mk("DIAMOND_TOP", "bearish", trigger, top,
                       trigger - height, s[-1][3], n - 1, close, extra,
                       closes=closes)
        if ctx <= -0.08:
            trigger = highs[-1]
            return _mk("DIAMOND_BOTTOM", "bullish", trigger, bottom,
                       trigger + height, s[-1][3], n - 1, close, extra,
                       closes=closes)
    return None


def horns(df):
    """Horn top/bottom: two spike bars with near-equal extremes separated
    by 1-5 bars (pipe is consecutive; horns are separated)."""
    n, close = len(df), float(df["close"].iloc[-1])
    atr = atr_wilder(df).iloc[-1]
    if not math.isfinite(atr) or atr <= 0:
        return []
    closes = list(df["close"].astype(float))
    out = []
    for i in range(n - 1, max(n - 8, 0), -1):
        for j in range(i - 2, max(i - 6, -1), -1):
            a, b = df.iloc[j], df.iloc[i]
            def spike(r, top):
                rng = r["high"] - r["low"]
                if rng < 1.0 * atr:
                    return False
                wick = (r["high"] - max(r["open"], r["close"])) if top else \
                    (min(r["open"], r["close"]) - r["low"])
                return wick >= 0.5 * rng
            if spike(a, True) and spike(b, True) \
                    and abs(a["high"] - b["high"]) <= 0.5 * atr:
                trigger = min(a["low"], b["low"]); inv = max(a["high"], b["high"])
                out.append(_mk("HORN_TOP", "bearish", trigger, inv,
                               trigger - (inv - trigger), i, n - 1, close,
                               {"fit_error": abs(a["high"] - b["high"]) / close,
                                "structure": 0.6}, closes=closes))
                return [x for x in out if x]
            if spike(a, False) and spike(b, False) \
                    and abs(a["low"] - b["low"]) <= 0.5 * atr:
                trigger = max(a["high"], b["high"]); inv = min(a["low"], b["low"])
                out.append(_mk("HORN_BOTTOM", "bullish", trigger, inv,
                               trigger + (trigger - inv), i, n - 1, close,
                               {"fit_error": abs(a["low"] - b["low"]) / close,
                                "structure": 0.6}, closes=closes))
                return [x for x in out if x]
    return []


def wolfe_wave(df, pivots):
    """Wolfe Wave (clean-room): 5 pivots in a converging wedge, point 5
    overshoots the 1-3 line; target is 1-4 line extrapolated (EPA)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=140, last_age=30)
    for j in range(len(p) - 5, -1, -1):
        s = p[j:j + 5]
        kinds = "".join(x[1] for x in s)
        if kinds not in ("LHLHL", "HLHLH") or s[-1][0] - s[0][0] < 30 \
                or (n - 1) - s[-1][0] > 15:
            continue
        bullish = kinds == "LHLHL"  # points 1,3,5 lows
        def line_at(a, b, x):
            return a[2] + (b[2] - a[2]) * (x - a[0]) / max(b[0] - a[0], 1)
        # wedge convergence: 2-4 line and 1-3 line approach each other
        gap_start = abs(s[1][2] - s[0][2]); gap_end = abs(s[3][2] - s[2][2])
        if gap_end >= 0.6 * gap_start:
            continue
        overshoot_line = line_at(s[0], s[2], s[4][0])
        target = line_at(s[0], s[3], n - 1)
        closes = list(df["close"].astype(float))
        if bullish:
            if not s[4][2] < overshoot_line * 0.99:  # point5 overshoots 1-3 line >=1%
                continue
            trigger = s[3][2]  # reclaim point 4 high area / wedge top
            # nearer trigger: midpoint of 4-5 leg
            trigger = (s[3][2] + s[4][2]) / 2
            if target <= trigger:
                continue
            return _mk("WOLFE_WAVE_BULLISH", "bullish", trigger, s[4][2],
                       target, s[4][3], n - 1, close,
                       {"fit_error": 0.04, "structure": 0.7,
                        "epa_target": round(float(target), 4)}, closes=closes)
        if not s[4][2] > overshoot_line * 1.01:
            continue
        trigger = (s[3][2] + s[4][2]) / 2
        if target >= trigger:
            continue
        return _mk("WOLFE_WAVE_BEARISH", "bearish", trigger, s[4][2],
                   target, s[4][3], n - 1, close,
                   {"fit_error": 0.04, "structure": 0.7,
                    "epa_target": round(float(target), 4)}, closes=closes)
    return None


def barr(df, pivots):
    """Bump-and-Run Reversal (clean-room): lead-in trend, steepening
    bump, then close back through lead-in trendline (the run).
    Top after rising lead-in; bottom mirrored."""
    n, close = len(df), float(df["close"].iloc[-1])
    closes = df["close"].to_numpy(dtype=float)
    if n < 70:
        return None
    for bullish in (False, True):  # False=BARR top
        # lead-in: bars -70..-35 slope; bump: -35..-10 steeper same sign;
        # run: last close crosses lead-in line extrapolated
        x1 = np.arange(35); lead = closes[-70:-35]
        bump = closes[-35:-10]
        if len(lead) < 35 or len(bump) < 25:
            continue
        ls, li = np.polyfit(x1, lead, 1)
        bs, bi = np.polyfit(np.arange(len(bump)), bump, 1)
        if lead[0] <= 0:
            continue
        lead_slope_pct = ls / lead[0]; bump_slope_pct = bs / bump[0]
        lead_line_now = li + ls * 69
        if not bullish:
            if not (0.0005 < lead_slope_pct < 0.004
                    and bump_slope_pct > 2 * lead_slope_pct
                    and bump.max() > lead_line_now
                    and close < lead_line_now
                    and closes[-11] >= li + ls * 59):
                continue
            inv = float(df["high"].iloc[-35:].max())
            height = inv - lead_line_now
            return _mk("BARR_TOP", "bearish", float(lead_line_now), inv,
                       float(lead_line_now - height), n - 1, n - 1, close,
                       {"fit_error": 0.05, "structure": 0.7},
                       closes=list(closes))
        if not (-0.004 < lead_slope_pct < -0.0005
                and bump_slope_pct < 2 * lead_slope_pct
                and bump.min() < lead_line_now
                and close > lead_line_now
                and closes[-11] <= li + ls * 59):
            continue
        inv = float(df["low"].iloc[-35:].min())
        height = lead_line_now - inv
        return _mk("BARR_BOTTOM", "bullish", float(lead_line_now), inv,
                   float(lead_line_now + height), n - 1, n - 1, close,
                   {"fit_error": 0.05, "structure": 0.7},
                   closes=list(closes))
    return None
