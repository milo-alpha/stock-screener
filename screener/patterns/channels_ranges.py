"""Channels, rectangles via triangle module, horizontal/TL S/R, chart levels."""
from __future__ import annotations
import math
import numpy as np
from .contract import _df, _mk, _fit
from .pivots import atr_wilder, confirmed_pivots

def chart_levels(df, pivots=None):
    """SR zones (cluster tol 0.5*ATR, >=2 touches) + trendlines (>=3 pts,
    max residual <= tol). Price structure only, not signals."""
    df = _df(df)
    atr = atr_wilder(df).iloc[-1] if len(df) else float("nan")
    if not math.isfinite(atr) or atr <= 0:
        return {"status": "insufficient_data", "atr14": None, "zones": [], "lines": []}
    if pivots is None:
        pivots = confirmed_pivots(df)
    last = float(df["close"].iloc[-1])
    tol = 0.5 * atr
    zones, lines = [], []
    for kind in ("L", "H"):
        points = [p for p in pivots if p[1] == kind][-12:]
        clusters = []
        for p in sorted(points, key=lambda x: x[2]):
            if clusters and p[2] - clusters[-1][0][2] <= tol:
                clusters[-1].append(p)
            else:
                clusters.append([p])
        for g in clusters:
            if len(g) < 2:
                continue
            lo, hi = g[0][2], g[-1][2]
            role = ("at_price" if lo <= last <= hi else
                    "support_candidate" if kind == "L" and hi < last else
                    "resistance_candidate" if kind == "H" and lo > last else
                    "historical_level")
            zones.append({"low": round(lo, 4), "high": round(hi, 4),
                          "role": role, "touches": len(g)})
        usable = points[-4:]
        if len(usable) >= 3:
            x = np.array([p[0] for p in usable], dtype=float)
            y = np.array([p[2] for p in usable], dtype=float)
            slope, intercept = np.polyfit(x, y, 1)
            resid = np.max(np.abs(y - (slope * x + intercept)))
            if resid <= tol:
                lines.append({
                    "kind": "low_pivot_line" if kind == "L" else "high_pivot_line",
                    "from": {"bar": int(x[0]), "price": round(float(slope * x[0] + intercept), 4)},
                    "to": {"bar": int(x[-1]), "price": round(float(slope * x[-1] + intercept), 4)},
                    "slope_per_bar": round(float(slope), 6)})
    return {"status": "ok", "atr14": round(float(atr), 4),
            "zones": zones, "lines": lines}


def _sr_clusters(df, pivots):
    """Horizontal zones by kind: [(kind, low, high, touches, confirm_idx)]"""
    atr = atr_wilder(df).iloc[-1] if len(df) else float("nan")
    if not math.isfinite(atr) or atr <= 0:
        return [], None
    tol = 0.5 * atr
    zones = []
    for kind in ("L", "H"):
        points = [p for p in pivots if p[1] == kind][-12:]
        clusters = []
        for p in sorted(points, key=lambda x: x[2]):
            if clusters and p[2] - clusters[-1][0][2] <= tol:
                clusters[-1].append(p)
            else:
                clusters.append([p])
        for g in clusters:
            if len(g) >= 2:
                zones.append((kind, g[0][2], g[-1][2], len(g),
                              max(x[3] for x in g)))
    return zones, atr


def _horizontal_sr(df, pivots):
    """Named horizontal support/resistance (nearest within 12%).
    Level-holding semantics: support = bullish level below/at price,
    trigger = zone high, stop = zone low, target = next resistance zone
    low (None -> RR unknown); resistance mirrored bearish. Status5 is
    forming while the level holds, expired once closed through.
    strong = >=3 touches (Finviz Strong analogue, a flag not a detector)."""
    n, close = len(df), float(df["close"].iloc[-1])
    zones, atr = _sr_clusters(df, pivots)
    if not zones:
        return []
    closes = list(df["close"].astype(float))
    out = []
    # Holding levels only: support zone must be at/below price (close
    # >= zone low), resistance at/above (close <= zone high). A zone
    # already closed through is historical, not a current named level.
    supports = [z for z in zones if z[0] == "L" and z[1] <= close
                and z[2] <= close * 1.02 and z[1] >= close * 0.88]
    resistances = [z for z in zones if z[0] == "H" and z[2] >= close
                   and z[1] >= close * 0.98 and z[2] <= close * 1.12]
    if supports:
        kind, lo, hi, touches, confirm = max(supports, key=lambda z: z[2])
        above = [z[1] for z in zones if z[0] == "H" and z[1] > close]
        target = min(above) if above else None
        out.append(_mk("HORIZONTAL_SUPPORT", "bullish", hi, lo, target,
                       confirm, n - 1, close,
                       {"level_pattern": True, "touches": touches,
                        "strong": touches >= 3,
                        "fit_error": (hi - lo) / close,
                        "structure": min(1.0, touches / 4)},
                       closes=closes))
    if resistances:
        kind, lo, hi, touches, confirm = min(resistances, key=lambda z: z[1])
        below = [z[2] for z in zones if z[0] == "L" and z[2] < close]
        target = max(below) if below else None
        out.append(_mk("HORIZONTAL_RESISTANCE", "bearish", lo, hi, target,
                       confirm, n - 1, close,
                       {"level_pattern": True, "touches": touches,
                        "strong": touches >= 3,
                        "fit_error": (hi - lo) / close,
                        "structure": min(1.0, touches / 4)},
                       closes=closes))
    return [x for x in out if x]


def _tl_sr(df, pivots):
    """Named trendline support/resistance: fit through last 3-4 same-kind
    confirmed pivots, max residual <=0.5 ATR, extrapolated to last bar,
    line within 12% on the correct side. Level-holding semantics like
    horizontal S/R; stop = line -/+ 0.5 ATR; target = opposite horizontal
    zone if any else None. strong = >=4 touches, or >=3 with residual
    <=0.25 ATR."""
    n, close = len(df), float(df["close"].iloc[-1])
    atr = atr_wilder(df).iloc[-1] if len(df) else float("nan")
    if not math.isfinite(atr) or atr <= 0:
        return []
    zones, _ = _sr_clusters(df, pivots)
    closes = list(df["close"].astype(float))
    out = []
    for kind in ("L", "H"):
        points = [p for p in pivots if p[1] == kind][-4:]
        best = None
        for count in (4, 3):
            usable = points[-count:]
            if len(usable) < count:
                continue
            if (n - 1) - usable[-1][0] > 35:
                continue
            slope, intercept = _fit(usable)
            resid = max(abs(q[2] - (slope * q[0] + intercept))
                        for q in usable)
            if resid > 0.5 * atr:
                continue
            line_now = slope * (n - 1) + intercept
            touches = sum(1 for q in points
                          if abs(q[2] - (slope * q[0] + intercept)) <= 0.5 * atr)
            best = (usable, slope, line_now, resid, touches)
            break
        if not best:
            continue
        usable, slope, line_now, resid, touches = best
        confirm = max(x[3] for x in usable)
        strong = bool(touches >= 4 or (touches >= 3 and resid <= 0.25 * atr))
        extra = {"level_pattern": True, "touches": touches, "strong": strong,
                 "slope_per_bar": round(float(slope), 6),
                 "fit_error": float(resid / close),
                 "structure": min(1.0, touches / 4)}
        if kind == "L" and close * 0.88 <= line_now <= close * 1.02:
            above = [z[1] for z in zones if z[0] == "H" and z[1] > close]
            out.append(_mk("TL_SUPPORT", "bullish", line_now,
                           line_now - 0.5 * atr,
                           min(above) if above else None,
                           confirm, n - 1, close, dict(extra), closes=closes))
        if kind == "H" and close * 0.98 <= line_now <= close * 1.12:
            below = [z[2] for z in zones if z[0] == "L" and z[2] < close]
            out.append(_mk("TL_RESISTANCE", "bearish", line_now,
                           line_now + 0.5 * atr,
                           max(below) if below else None,
                           confirm, n - 1, close, dict(extra), closes=closes))
    return [x for x in out if x]

horizontal_sr = _horizontal_sr


tl_sr = _tl_sr

