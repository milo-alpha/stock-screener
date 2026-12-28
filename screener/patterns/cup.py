"""Cup-and-handle family + scallop."""
from __future__ import annotations
import numpy as np
from .contract import _df, _mk

def cup_handle_candidate(df, pivots):
    """HLHL: left rim, cup bottom, right rim, handle low."""
    df = _df(df)
    for j in range(len(pivots) - 4, -1, -1):
        a, b, c, d = pivots[j:j + 4]
        if a[1] + b[1] + c[1] + d[1] != "HLHL":
            continue
        left, low, right, handle_low = a[2], b[2], c[2], d[2]
        cup_depth = 1 - low / left
        handle_depth = 1 - handle_low / right
        if not (30 <= c[0] - a[0] <= 180 and 5 <= d[0] - c[0] <= 25
                and min(b[0] - a[0], c[0] - b[0]) >= 8
                and 0.12 <= cup_depth <= 0.35
                and abs(right / left - 1) <= 0.08
                and 0.03 <= handle_depth <= 0.12
                and handle_low > (low + right) / 2
                and len(df) - 1 - d[0] <= 25):
            continue
        bowl = df["close"].iloc[a[0]:c[0] + 1]
        if (bowl <= low + 0.25 * (left - low)).sum() < 4:
            continue
        return {"pattern": "CUP_HANDLE", "pivot": right,
                "invalidation": handle_low,
                "target": right + (right - low),
                "fit_error": abs(right / left - 1),
                "structure": min(1.0, cup_depth / 0.25),
                "cup_depth": round(cup_depth, 4),
                "handle_depth": round(handle_depth, 4),
                "pivot_idx": c[0], "pivot_confirm_idx": d[3]}
    return None


def _inverse_cup_handle(df, pivots):
    """Bearish mirror of cup-handle: L H L H = left rim, dome top, right
    rim, handle bounce high. Trigger = right rim, stop = handle high,
    target = trigger - dome height."""
    n, close = len(df), float(df["close"].iloc[-1])
    for j in range(len(pivots) - 4, -1, -1):
        a, b, c, d = pivots[j:j + 4]
        if a[1] + b[1] + c[1] + d[1] != "LHLH":
            continue
        left, dome, right, handle_high = a[2], b[2], c[2], d[2]
        dome_height = dome / left - 1
        handle_bounce = handle_high / right - 1
        if not (30 <= c[0] - a[0] <= 180 and 5 <= d[0] - c[0] <= 25
                and min(b[0] - a[0], c[0] - b[0]) >= 8
                and 0.12 <= dome_height <= 0.35
                and abs(right / left - 1) <= 0.08
                and 0.03 <= handle_bounce <= 0.12
                and handle_high < (dome + right) / 2
                and len(df) - 1 - d[0] <= 25):
            continue
        bowl = df["close"].iloc[a[0]:c[0] + 1]
        if (bowl >= dome - 0.25 * (dome - left)).sum() < 4:
            continue
        return _mk("INVERSE_CUP_HANDLE", "bearish", right, handle_high,
                   right - (dome - right), d[3], n - 1, close,
                   {"dome_height": round(dome_height, 4),
                    "handle_bounce": round(handle_bounce, 4),
                    "fit_error": abs(right / left - 1),
                    "structure": min(1.0, dome_height / 0.25)},
                   closes=list(df["close"].astype(float)))
    return None

inverse_cup_handle = _inverse_cup_handle



def scallop(df, bullish):
    """Scallop (J / inverted-J): curved base then rise through rim
    (ascending, bullish) or curved top then fall through rim.
    Quadratic fit, vertex in first 2/3, rim break is trigger."""
    n, close = len(df), float(df["close"].iloc[-1])
    closes = df["close"].to_numpy(dtype=float)
    for w in [x for x in (90, 60, 40) if x <= n]:
        y = closes[-w:]
        if not np.isfinite(y).all() or (y <= 0).any():
            continue
        x = np.linspace(0, 1, w)
        a, b, c0 = np.polyfit(x, y, 2)
        if bullish and a <= 0:
            continue
        if not bullish and a >= 0:
            continue
        vx = -b / (2 * a)
        if not 0.15 <= vx <= 0.65:
            continue
        fitted = a * x ** 2 + b * x + c0
        ss_tot = float(((y - y.mean()) ** 2).sum())
        if ss_tot <= 0:
            continue
        r2 = 1 - float(((y - fitted) ** 2).sum()) / ss_tot
        if r2 < 0.65:
            continue
        vertex = a * vx ** 2 + b * vx + c0
        rim = fitted[0]
        depth = abs(rim - vertex) / rim if rim > 0 else 0
        if not 0.08 <= depth <= 0.40:
            continue
        # scallop differs from rounding: end has already travelled back
        # at least 70% of depth toward/past rim
        travelled = abs(close - vertex) / abs(rim - vertex) if rim != vertex else 0
        if travelled < 0.70:
            continue
        if bullish:
            return _mk("ASCENDING_SCALLOP", "bullish", float(rim),
                       float(vertex + 0.5 * (rim - vertex)),
                       float(rim + (rim - vertex)), n - 1, n - 1, close,
                       {"window_bars": w, "r2": round(float(r2), 3),
                        "fit_error": float(1 - r2) * 0.10,
                        "structure": min(1.0, depth / 0.25)},
                       closes=list(closes))
        return _mk("DESCENDING_SCALLOP", "bearish", float(rim),
                   float(vertex - 0.5 * (vertex - rim)),
                   float(rim - (vertex - rim)), n - 1, n - 1, close,
                   {"window_bars": w, "r2": round(float(r2), 3),
                    "fit_error": float(1 - r2) * 0.10,
                    "structure": min(1.0, depth / 0.25)},
                   closes=list(closes))
    return None
