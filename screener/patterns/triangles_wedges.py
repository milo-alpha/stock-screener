"""Triangles, wedges, broadening formations."""
from __future__ import annotations
import numpy as np
from .contract import _mk, _recent, _fit

def _triangle_channel_rectangle(df, pivots):
    """Line-based patterns over last <=90 bars; returns list (may be
    several; caller ranks by trigger distance)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=90, last_age=35)
    highs = [x for x in p if x[1] == "H"][-3:]
    lows = [x for x in p if x[1] == "L"][-3:]
    if len(highs) < 2 or len(lows) < 2:
        return []
    span = max(highs[-1][0], lows[-1][0]) - min(highs[0][0], lows[0][0])
    if span < 20:
        return []
    hs, hi_ = _fit(highs); ls, li_ = _fit(lows)
    x0, x1 = min(highs[0][0], lows[0][0]), n - 1
    up0, up1 = hs * x0 + hi_, hs * x1 + hi_
    lo0, lo1 = ls * x0 + li_, ls * x1 + li_
    width0, width1 = up0 - lo0, up1 - lo1
    if width0 <= 0 or width0 / close < 0.04 or up1 <= lo1:
        return []
    confirm = max(x[3] for x in highs + lows)
    resid = max([abs(y - (hs * x + hi_)) for x, y in
                 ((q[0], q[2]) for q in highs)] +
                [abs(y - (ls * x + li_)) for x, y in
                 ((q[0], q[2]) for q in lows)]) / close
    fit = {"fit_error": float(resid),
           "structure": min(1.0, width0 / close / 0.20)}
    out = []
    flat_h = abs(up1 - up0) / close <= 0.02
    flat_l = abs(lo1 - lo0) / close <= 0.02
    rising_l, falling_h = ls > 0 and not flat_l, hs < 0 and not flat_h
    converging = width1 < 0.75 * width0
    # rectangle: both boundaries flat (checked before triangles/channel)
    if flat_h and flat_l and width1 >= 0.7 * width0:
        out.append(_mk("RECTANGLE", "neutral", up1, lo1, up1 + width1,
                       confirm, n - 1, close, dict(fit),
                       closes=list(df['close'].astype(float))))
        return out
    if converging:
        if flat_h and rising_l:
            out.append(_mk("ASCENDING_TRIANGLE", "bullish", up1, lo1,
                           up1 + width0, confirm, n - 1, close, dict(fit),
                           closes=list(df['close'].astype(float))))
        elif flat_l and falling_h:
            out.append(_mk("DESCENDING_TRIANGLE", "bearish", lo1, up1,
                           lo1 - width0, confirm, n - 1, close, dict(fit),
                           closes=list(df['close'].astype(float))))
        elif falling_h and rising_l:
            # Context variants are distinct only by the pre-pattern trend
            # (>=8% move into the pattern over the prior 30 bars, known at
            # pattern start: no lookahead). No clear context -> generic
            # neutral SYMMETRIC_TRIANGLE, RR unknown while forming.
            pre = df["close"].iloc[max(0, x0 - 30):x0 + 1]
            ctx = (float(pre.iloc[-1]) / float(pre.iloc[0]) - 1
                   if len(pre) >= 10 and float(pre.iloc[0]) > 0 else 0.0)
            if ctx >= 0.08:
                out.append(_mk("SYMMETRIC_TRIANGLE_BULLISH", "bullish",
                               up1, lo1, up1 + width0, confirm, n - 1, close,
                               {**fit, "context_trend_pct": round(ctx * 100, 2),
                                "aliases": ["SYMMETRIC_TRIANGLE"]},
                               closes=list(df['close'].astype(float))))
            elif ctx <= -0.08:
                out.append(_mk("SYMMETRIC_TRIANGLE_BEARISH", "bearish",
                               lo1, up1, lo1 - width0, confirm, n - 1, close,
                               {**fit, "context_trend_pct": round(ctx * 100, 2),
                                "aliases": ["SYMMETRIC_TRIANGLE"]},
                               closes=list(df['close'].astype(float))))
            else:
                out.append(_mk("SYMMETRIC_TRIANGLE", "neutral", up1, lo1,
                               up1 + width0, confirm, n - 1, close,
                               {**fit, "context_trend_pct": round(ctx * 100, 2)},
                               closes=list(df['close'].astype(float))))
        if out:
            return out
    # channel: roughly parallel boundaries, width preserved
    if abs(hs - ls) * span / close <= 0.02 and width1 >= 0.7 * width0 \
            and len(highs) >= 3 and len(lows) >= 3:
        slope = (hs + ls) / 2
        drift = slope * span / close
        name = ("CHANNEL_UP" if drift > 0.02 else
                "CHANNEL_DOWN" if drift < -0.02 else "CHANNEL")
        out.append(_mk(name, "neutral", up1, lo1, up1 + width1,
                       confirm, n - 1, close,
                       {**fit, "slope_per_bar": round(float(slope), 6),
                        "aliases": ["CHANNEL"],
                        "context_direction": ("bullish" if name == "CHANNEL_UP"
                                              else "bearish" if name == "CHANNEL_DOWN"
                                              else "neutral")},
                       closes=list(df['close'].astype(float))))
    return out


def _wedge(df, pivots):
    """Both rails same-sign slope, converging width1 < 0.6*width0."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=90, last_age=35)
    highs = [x for x in p if x[1] == "H"][-3:]
    lows = [x for x in p if x[1] == "L"][-3:]
    if len(highs) < 2 or len(lows) < 2:
        return None
    span = max(highs[-1][0], lows[-1][0]) - min(highs[0][0], lows[0][0])
    if span < 20:
        return None
    hs, hi_ = _fit(highs); ls, li_ = _fit(lows)
    x0, x1 = min(highs[0][0], lows[0][0]), n - 1
    up0, up1 = hs * x0 + hi_, hs * x1 + hi_
    lo0, lo1 = ls * x0 + li_, ls * x1 + li_
    w0, w1 = up0 - lo0, up1 - lo1
    if w0 <= 0 or w1 <= 0 or w1 >= 0.6 * w0 or w0 / close < 0.04:
        return None
    confirm = max(x[3] for x in highs + lows)
    closes = list(df["close"].astype(float))
    # No separate generic WEDGE detector: rising/falling wedges are the
    # two converging same-slope cases; "WEDGE" is an alias (Finviz parity
    # naming) to avoid double-counting the same geometry.
    resid = max([abs(q[2] - (hs * q[0] + hi_)) for q in highs] +
                [abs(q[2] - (ls * q[0] + li_)) for q in lows]) / close
    fit = {"fit_error": float(resid), "aliases": ["WEDGE"],
           "structure": min(1.0, w0 / close / 0.20)}
    if hs > 0 and ls > 0:
        return _mk("RISING_WEDGE", "bearish", lo1, up1, lo1 - w0,
                   confirm, n - 1, close, {**fit, "aliases": ["WEDGE", "WEDGE_UP"]},
                   closes=closes)
    if hs < 0 and ls < 0:
        return _mk("FALLING_WEDGE", "bullish", up1, lo1, up1 + w0,
                   confirm, n - 1, close, {**fit, "aliases": ["WEDGE", "WEDGE_DOWN"]},
                   closes=closes)
    return None


def _broadening(df, pivots):
    """Alternating pivots, highs rising and lows falling (megaphone).
    Tagged high-risk chop zone via extra flag; neutral direction."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=120, last_age=35)
    for j in range(len(p) - 5, -1, -1):
        s = p[j:j + 5]
        kinds = "".join(x[1] for x in s)
        if kinds not in ("HLHLH", "LHLHL") or s[-1][0] - s[0][0] < 20:
            continue
        hs = [x[2] for x in s if x[1] == "H"]
        ls = [x[2] for x in s if x[1] == "L"]
        if len(hs) < 2 or len(ls) < 2:
            continue
        if not (all(b > a for a, b in zip(hs, hs[1:]))
                and all(b < a for a, b in zip(ls, ls[1:]))):
            continue
        top, bottom = max(hs), min(ls)
        if (top - bottom) / close < 0.06 or (n - 1) - s[-1][0] > 20:
            continue
        first_w = abs(s[1][2] - s[0][2]); last_w = abs(s[-1][2] - s[-2][2])
        if last_w < 1.3 * first_w:
            continue
        if min(abs(close / top - 1), abs(close / bottom - 1)) > 0.15:
            continue
        name = "BROADENING_TOP" if kinds == "HLHLH" else "BROADENING_BOTTOM"
        return _mk(name, "neutral", top, bottom, top + (top - bottom),
                   s[-1][3], n - 1, close, {"high_risk_chop": True},
                   closes=list(df["close"].astype(float)))
    return None

triangle_channel_rectangle = _triangle_channel_rectangle


wedge = _wedge


broadening = _broadening



def broadening_subtypes(df, pivots):
    """Right-angled broadening (one flat rail, other expanding) and
    broadening wedge (both rails same-direction, diverging).
    Clean-room; subtype flags on generic broadening are in _broadening
    extra via scan annotation. These are distinct geometries the generic
    megaphone detector does not capture."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=120, last_age=35)
    highs = [x for x in p if x[1] == "H"][-3:]
    lows = [x for x in p if x[1] == "L"][-3:]
    if len(highs) < 2 or len(lows) < 2:
        return []
    span = max(highs[-1][0], lows[-1][0]) - min(highs[0][0], lows[0][0])
    if span < 20:
        return []
    hs, hi_ = _fit(highs); ls, li_ = _fit(lows)
    x0, x1 = min(highs[0][0], lows[0][0]), n - 1
    up0, up1 = hs * x0 + hi_, hs * x1 + hi_
    lo0, lo1 = ls * x0 + li_, ls * x1 + li_
    w0, w1 = up0 - lo0, up1 - lo1
    if w0 <= 0 or w1 < 1.3 * w0 or w0 / close < 0.04 or up1 <= lo1:
        return []
    confirm = max(x[3] for x in highs + lows)
    closes = list(df["close"].astype(float))
    flat_h = abs(up1 - up0) / close <= 0.02
    flat_l = abs(lo1 - lo0) / close <= 0.02
    fit = {"fit_error": 0.04, "structure": min(1.0, w0 / close / 0.20),
           "high_risk_chop": True}
    out = []
    if flat_h and ls < 0 and not flat_l:
        out.append(_mk("BROADENING_RIGHT_ANGLED_DESCENDING", "neutral",
                       up1, lo1, up1 + w1, confirm, n - 1, close,
                       {**fit, "subtype": "right_angled_descending"},
                       closes=closes))
    elif flat_l and hs > 0 and not flat_h:
        out.append(_mk("BROADENING_RIGHT_ANGLED_ASCENDING", "neutral",
                       up1, lo1, up1 + w1, confirm, n - 1, close,
                       {**fit, "subtype": "right_angled_ascending"},
                       closes=closes))
    elif hs > 0 and ls > 0 and hs > ls:
        out.append(_mk("BROADENING_WEDGE_ASCENDING", "neutral",
                       up1, lo1, up1 + w1, confirm, n - 1, close,
                       {**fit, "subtype": "wedge_ascending"}, closes=closes))
    elif hs < 0 and ls < 0 and ls < hs:
        out.append(_mk("BROADENING_WEDGE_DESCENDING", "neutral",
                       up1, lo1, up1 + w1, confirm, n - 1, close,
                       {**fit, "subtype": "wedge_descending"}, closes=closes))
    return [x for x in out if x]
