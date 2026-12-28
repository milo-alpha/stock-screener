"""Reversal family: double/triple/multiple, H&S, rounding."""
from __future__ import annotations
import numpy as np
from .contract import _mk, _recent

def _double(df, pivots, bullish):
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n)
    kinds = "LHL" if bullish else "HLH"
    for j in range(len(p) - 3, -1, -1):
        a, b, c = p[j:j + 3]
        if "".join(x[1] for x in (a, b, c)) != kinds:
            continue
        if min(a[2], b[2], c[2]) <= 0:
            continue
        if c[0] - a[0] < 10 or abs(c[2] / a[2] - 1) > 0.03 \
                or (n - 1) - c[0] > 20:
            continue
        # reversal context: >=8% move into first extreme over prior 30 bars
        pre = df.iloc[max(0, a[0] - 30):a[0] + 1]
        if bullish and float(pre["high"].max()) < a[2] * 1.08:
            continue
        if not bullish and float(pre["low"].min()) > a[2] * 0.92:
            continue
        neck, extreme = b[2], (min(a[2], c[2]) if bullish else max(a[2], c[2]))
        height = abs(neck - extreme)
        if height / neck < 0.04:
            continue
        target = neck + height if bullish else neck - height
        return _mk("DOUBLE_BOTTOM" if bullish else "DOUBLE_TOP",
                   "bullish" if bullish else "bearish",
                   neck, extreme, target, c[3], n - 1, close,
                   {"fit_error": abs(c[2] / a[2] - 1),
                    "structure": min(1.0, height / neck / 0.15)},
                   closes=list(df['close'].astype(float)))
    return None


def _head_shoulders(df, pivots, inverse):
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=160, last_age=40)
    kinds = "LHLHL" if inverse else "HLHLH"
    for j in range(len(p) - 5, -1, -1):
        s = p[j:j + 5]
        if "".join(x[1] for x in s) != kinds:
            continue
        sh1, neck1, head, neck2, sh2 = [x[2] for x in s]
        if min(sh1, neck1, head, neck2, sh2) <= 0:
            continue
        pre = df.iloc[max(0, s[0][0] - 30):s[0][0] + 1]
        if inverse and float(pre["high"].max()) < sh1 * 1.08:
            continue
        if not inverse and float(pre["low"].min()) > sh1 * 0.92:
            continue
        if abs(sh2 / sh1 - 1) > 0.05 or s[4][0] - s[0][0] < 20 \
                or (n - 1) - s[4][0] > 20:
            continue
        if inverse:
            if not (head < sh1 * 0.97 and head < sh2 * 0.97):
                continue
        elif not (head > sh1 * 1.03 and head > sh2 * 1.03):
            continue
        # neckline through the two neck pivots, extrapolated to last bar
        slope = (neck2 - neck1) / max(s[3][0] - s[1][0], 1)
        neck_last = neck2 + slope * ((n - 1) - s[3][0])
        neck_head = neck1 + slope * (s[2][0] - s[1][0])
        height = abs(head - neck_head)
        if neck_last <= 0 or height / neck_last < 0.04:
            continue
        target = neck_last + height if inverse else neck_last - height
        return _mk("INVERSE_HEAD_SHOULDERS" if inverse else "HEAD_SHOULDERS",
                   "bullish" if inverse else "bearish",
                   neck_last, sh2, target, s[4][3], n - 1, close,
                   {"fit_error": abs(sh2 / sh1 - 1),
                    "structure": min(1.0, height / neck_last / 0.15)},
                   closes=list(df['close'].astype(float)))
    return None


def _triple_multiple(df, pivots, bullish):
    """Triple (3 extremes) / multiple (>=4 extremes) top/bottom.
    Extremes within 3% of their mean; neckline = most extreme intervening
    pivot in breakout direction; measured-move target. Multiple supersedes
    triple supersedes double (suppression in evaluate_chart_patterns)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=180, last_age=40)
    for count in (4, 3):  # extremes count
        seq_len = 2 * count - 1
        kinds = ("L" if bullish else "H")
        for j in range(len(p) - seq_len, -1, -1):
            s = p[j:j + seq_len]
            if any(x[1] != (kinds if i % 2 == 0 else ("H" if bullish else "L"))
                   for i, x in enumerate(s)):
                continue
            extremes = [x[2] for x in s[::2]]
            necks = [x[2] for x in s[1::2]]
            if min(extremes + necks) <= 0:
                continue
            mean_ext = sum(extremes) / len(extremes)
            if max(abs(e / mean_ext - 1) for e in extremes) > 0.03:
                continue
            if s[-1][0] - s[0][0] < 20 or (n - 1) - s[-1][0] > 20:
                continue
            pre = df.iloc[max(0, s[0][0] - 30):s[0][0] + 1]
            if bullish and float(pre["high"].max()) < extremes[0] * 1.08:
                continue
            if not bullish and float(pre["low"].min()) > extremes[0] * 0.92:
                continue
            if bullish:
                neck, extreme = max(necks), min(extremes)
                height = neck - extreme
                if height / neck < 0.04:
                    continue
                name = "MULTIPLE_BOTTOM" if count == 4 else "TRIPLE_BOTTOM"
                return _mk(name, "bullish", neck, extreme, neck + height,
                           s[-1][3], n - 1, close,
                           {"touches": count,
                            "fit_error": max(abs(e / mean_ext - 1) for e in extremes),
                            "structure": min(1.0, height / neck / 0.15)},
                           closes=list(df["close"].astype(float)))
            else:
                neck, extreme = min(necks), max(extremes)
                height = extreme - neck
                if height / neck < 0.04:
                    continue
                name = "MULTIPLE_TOP" if count == 4 else "TRIPLE_TOP"
                return _mk(name, "bearish", neck, extreme, neck - height,
                           s[-1][3], n - 1, close,
                           {"touches": count,
                            "fit_error": max(abs(e / mean_ext - 1) for e in extremes),
                            "structure": min(1.0, height / neck / 0.15)},
                           closes=list(df["close"].astype(float)))
    return None


def _rounding(df, bullish):
    """Rounding bottom/top (saucer): quadratic fit to closes over the
    longest fitting window (120/90/60/40/full>=20 bars). Curvature sign,
    vertex in middle half, R2>=0.55, depth 8-40%, rims within 10%.
    Fit uses only bars up to last bar; confirm_idx = last bar, so a
    breakout is only claimed from the last close (no back-dating)."""
    n, close = len(df), float(df["close"].iloc[-1])
    closes = df["close"].to_numpy(dtype=float)
    windows = [w for w in (120, 90, 60, 40) if w <= n]
    if n >= 20 and (not windows or windows[-1] != n):
        windows.append(n)
    for w in windows:
        y = closes[-w:]
        if not np.isfinite(y).all() or (y <= 0).any():
            continue
        x = np.linspace(0, 1, w)
        a, b, c0 = np.polyfit(x, y, 2)
        if bullish and a <= 0:
            continue
        if not bullish and a >= 0:
            continue
        vertex_x = -b / (2 * a)
        if not 0.25 <= vertex_x <= 0.75:
            continue
        fitted = a * x ** 2 + b * x + c0
        ss_res = float(((y - fitted) ** 2).sum())
        ss_tot = float(((y - y.mean()) ** 2).sum())
        if ss_tot <= 0:
            continue
        r2 = 1 - ss_res / ss_tot
        if r2 < 0.55:
            continue
        rim = (fitted[0] + fitted[-1]) / 2
        vertex = a * vertex_x ** 2 + b * vertex_x + c0
        if rim <= 0 or abs(fitted[-1] / fitted[0] - 1) > 0.10:
            continue
        depth = abs(rim - vertex) / rim
        if not 0.08 <= depth <= 0.40:
            continue
        # end slope must head back toward the rim
        end_slope = 2 * a + b
        if bullish and end_slope <= 0:
            continue
        if not bullish and end_slope >= 0:
            continue
        if bullish:
            trigger, inv = max(fitted[0], fitted[-1]), vertex
            target = trigger + (trigger - vertex)
            name, direction = "ROUNDING_BOTTOM", "bullish"
        else:
            trigger, inv = min(fitted[0], fitted[-1]), vertex
            target = trigger - (vertex - trigger)
            name, direction = "ROUNDING_TOP", "bearish"
        return _mk(name, direction, float(trigger), float(inv),
                   float(target), n - 1, n - 1, close,
                   {"window_bars": w, "r2": round(float(r2), 3),
                    "depth": round(float(depth), 4),
                    "fit_error": float(1 - r2) * 0.10,
                    "structure": min(1.0, depth / 0.25)},
                   closes=list(closes))
    return None

double = _double


head_shoulders = _head_shoulders


triple_multiple = _triple_multiple


rounding = _rounding



def complex_hs_variant(df, pivots, inverse):
    """Complex H&S variant flag detector: H&S with an extra shoulder
    (7-pivot sequence). Returns signal only as variant-flagged H&S;
    scan suppresses it when plain H&S same side exists (flag merged)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=200, last_age=40)
    kinds = "LHLHLHL" if inverse else "HLHLHLH"
    for j in range(len(p) - 7, -1, -1):
        s = p[j:j + 7]
        if "".join(x[1] for x in s) != kinds or (n - 1) - s[-1][0] > 20 \
                or s[-1][0] - s[0][0] < 30:
            continue
        vals = [x[2] for x in s]
        if min(vals) <= 0:
            continue
        shoulders = [vals[0], vals[2], vals[4], vals[6]]
        head = vals[3]
        necks = [vals[1], vals[5]]
        if inverse:
            if not all(head < sh * 0.97 for sh in shoulders):
                continue
            neck = max(necks); height = neck - head
            if height / neck < 0.04:
                continue
            return _mk("COMPLEX_INVERSE_HEAD_SHOULDERS", "bullish", neck,
                       min(shoulders), neck + height, s[-1][3], n - 1, close,
                       {"variant": "complex", "fit_error": 0.04,
                        "structure": min(1.0, height / neck / 0.15)},
                       closes=list(df["close"].astype(float)))
        if not all(head > sh * 1.03 for sh in shoulders):
            continue
        neck = min(necks); height = head - neck
        if height / neck < 0.04:
            continue
        return _mk("COMPLEX_HEAD_SHOULDERS", "bearish", neck,
                   max(shoulders), neck - height, s[-1][3], n - 1, close,
                   {"variant": "complex", "fit_error": 0.04,
                    "structure": min(1.0, height / neck / 0.15)},
                   closes=list(df["close"].astype(float)))
    return None
