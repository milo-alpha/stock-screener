"""Confirmed pivots / ATR. Pivot at i known at i+right; no lookahead."""
from __future__ import annotations
import numpy as np
import pandas as pd
from .contract import _df

def atr_wilder(df, n=14):
    """Wilder ATR via ewm alpha=1/n on true range. Returns Series."""
    df = _df(df)
    prev = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def confirmed_pivots(df, left=3, right=3):
    """[(idx, 'H'|'L', price, confirm_idx)] alternating, unique extremes only.
    A bar that is both H and L extreme is skipped (order unknowable from OHLC).
    Same-kind consecutive pivots merge keeping the more extreme."""
    df = _df(df)
    high, low = df["high"].to_numpy(dtype=float), df["low"].to_numpy(dtype=float)
    out = []
    for i in range(left, len(df) - right):
        hits = []
        for arr, kind, fn in ((high, "H", np.max), (low, "L", np.min)):
            w = arr[i - left:i + right + 1]
            if np.isfinite(w).all() and w[left] == fn(w) and (w == w[left]).sum() == 1:
                hits.append((i, kind, float(w[left]), i + right))
        if len(hits) != 1:
            continue
        p = hits[0]
        if out and out[-1][1] == p[1]:
            old = out[-1]
            if (p[2] > old[2]) if p[1] == "H" else (p[2] < old[2]):
                out[-1] = p
        else:
            out.append(p)
    return out
