"""Phase 2 patterns per FSD v3.3.2 §7 (muse.patterns.v1), Neon co-design.

Pure functions on pandas DataFrame [open,high,low,close,volume] oldest..newest,
closed bars only. Candidate detection uses confirmed pivots only (no lookahead:
a pivot at i is known at i+right). Breakout cannot trigger on/before the
pivot confirmation bar.
"""
from __future__ import annotations
import math
import numpy as np
import pandas as pd

PATTERN_VERSION = "muse.patterns.v1"
MIN_BARS_PATTERN = 60
MIN_BARS_BREAKOUT = 51


def _df(bars) -> pd.DataFrame:
    if isinstance(bars, pd.DataFrame):
        return bars.reset_index(drop=True)
    return pd.DataFrame({k: bars.get(k) or [] for k in
                         ("open", "high", "low", "close", "volume")})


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
                "contractions": [round(d, 4) for d in depths],
                "pivot_idx": highs[-1][0],
                "pivot_confirm_idx": max(x[3] for x in legs),
                "vol_dry_up": True}
    return None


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
                "cup_depth": round(cup_depth, 4),
                "handle_depth": round(handle_depth, 4),
                "pivot_idx": c[0], "pivot_confirm_idx": d[3]}
    return None


def _vol_ratio(df, idx):
    """Volume at idx vs prior 50 complete bars mean. None if unavailable."""
    v = df["volume"]
    if idx < 50 or idx >= len(df):
        return None
    base = v.iloc[idx - 50:idx]
    if len(base) < 50 or not base.notna().all() or base.mean() <= 0 \
            or pd.isna(v.iloc[idx]):
        return None
    return float(v.iloc[idx] / base.mean())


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
    trig = None
    for i in range(setup["pivot_confirm_idx"] + 1, len(df)):
        if float(df["close"].iloc[i]) > pivot:
            trig = i
            break
        if float(df["close"].iloc[i]) <= inv:
            break
    if trig is None:
        dist = (close / pivot - 1) * 100
        out["state"] = "extended" if dist > extended_pct else "candidate"
        return out
    out["triggered_idx"] = trig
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


def evaluate_pattern(df, trend_ok):
    """Full per-ticker pattern evaluation. trend_ok: Minervini 1,5,6 all pass.
    Returns pat dict for scan row (pattern may be None)."""
    df = _df(df)
    atr = atr_wilder(df).iloc[-1] if len(df) >= 14 else float("nan")
    base = {"pattern": None, "state": "no_setup", "pivot": None,
            "invalidation": None, "dist_pct": None, "triggered_idx": None,
            "confirmed_idx": None, "confirm_vol_ratio": None,
            "atr14": round(float(atr), 4) if math.isfinite(atr) else None,
            "trend_ok": bool(trend_ok), "version": PATTERN_VERSION}
    if len(df) < MIN_BARS_PATTERN or not np.isfinite(
            df[["high", "low", "close"]].tail(MIN_BARS_PATTERN).to_numpy(dtype=float)).all():
        base["state"] = "insufficient_data"
        return base
    pivots = confirmed_pivots(df)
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
    return out


# ---------------------------------------------------------------------------
# Additional chart patterns (muse.chart_patterns.v1), confirmed pivots only.
# Status at last bar: confirmed = close beyond trigger in pattern direction
# (crossing evaluated only after last pivot confirmation), invalidated =
# close beyond invalidation, else candidate. Bullish patterns failing the
# Minervini 1/5/6 trend gate are relabelled similar_not_uptrend (raw_status
# preserved), mirroring VCP. Primary = candidate/confirmed nearest trigger.
CHART_PATTERN_VERSION = "muse.chart_patterns.v2"
_CHART_ZH = {
    "DOUBLE_BOTTOM": "雙底", "DOUBLE_TOP": "雙頂",
    "HEAD_SHOULDERS": "頭肩頂", "INVERSE_HEAD_SHOULDERS": "頭肩底",
    "ASCENDING_TRIANGLE": "上升三角形", "DESCENDING_TRIANGLE": "下降三角形",
    "SYMMETRIC_TRIANGLE": "對稱三角形", "BULL_FLAG": "牛旗",
    "BEAR_FLAG": "熊旗", "CHANNEL": "通道", "RECTANGLE": "矩形區間",
    "HIGH_TIGHT_FLAG": "高而緊旗形", "RISING_WEDGE": "上升楔形",
    "FALLING_WEDGE": "下降楔形", "BROADENING_TOP": "擴散頂",
    "BROADENING_BOTTOM": "擴散底", "PIPE_TOP": "管狀頂",
    "PIPE_BOTTOM": "管狀底", "ISLAND_REVERSAL_TOP": "島形反轉頂",
    "ISLAND_REVERSAL_BOTTOM": "島形反轉底",
}


def _mk(pattern, direction, trigger, invalidation, target, confirm_idx,
        last_idx, close, extra=None, closes=None):
    """Assemble pattern dict + status. trigger = breakout level in
    direction (for neutral, upper boundary; lower = invalidation).
    Current-pattern gates: confirmed/invalidated crossing must be within
    last 10 bars (else stale -> None); candidate must be within 12% of
    trigger (else not actionable -> None)."""
    dist = (close / trigger - 1) * 100 if trigger else None
    if closes is not None:
        def _cross_age(level, above):
            for i in range(max(confirm_idx + 1, 0), len(closes)):
                if (closes[i] > level) if above else (closes[i] < level):
                    return last_idx - i
            return None
        if direction == "bullish":
            age = _cross_age(trigger, True) if close > trigger else \
                _cross_age(invalidation, False) if close <= invalidation else None
            if age is not None and age > 10:
                return None
            if close <= trigger and close > invalidation and abs(dist) > 12:
                return None
        elif direction == "bearish":
            age = _cross_age(trigger, False) if close < trigger else \
                _cross_age(invalidation, True) if close >= invalidation else None
            if age is not None and age > 10:
                return None
            if close >= trigger and close < invalidation and abs(dist) > 12:
                return None
        else:
            if close > trigger or close < invalidation:
                age = _cross_age(trigger, True) if close > trigger else \
                    _cross_age(invalidation, False)
                if age is not None and age > 10:
                    return None
            elif min(abs(dist), abs((close / invalidation - 1) * 100)) > 12:
                return None
    if direction == "bullish":
        status = ("confirmed" if close > trigger else
                  "invalidated" if close <= invalidation else "candidate")
    elif direction == "bearish":
        status = ("confirmed" if close < trigger else
                  "invalidated" if close >= invalidation else "candidate")
    else:  # neutral two-sided: breakout either side confirms, direction flips
        if close > trigger:
            status, direction = "confirmed", "bullish"
        elif close < invalidation:
            status, direction = "confirmed", "bearish"
            dist = (close / invalidation - 1) * 100
            if target is not None and trigger is not None:
                target = invalidation - (target - trigger)
            trigger, invalidation = invalidation, trigger
        else:
            status = "candidate"
    # Target floor: measured-move targets that are non-positive, on the
    # wrong side of the trigger, or >100% away are not meaningful -> null
    # (panel shows —). Detection itself is kept.
    if target is not None:
        if target <= 0 or not trigger or abs(target / trigger - 1) > 1.0 \
                or (direction == "bullish" and target <= trigger) \
                or (direction == "bearish" and target >= trigger):
            target = None
    # Extended: confirmed but already >5% past trigger (mirrors VCP
    # extended concept). Status stays confirmed; label flags extension.
    extended = bool(status == "confirmed" and dist is not None
                    and abs(dist) > 5)
    status_label = {"confirmed": "已延伸" if extended else "已確認",
                    "candidate": "候選", "invalidated": "已失效"}[status]
    out = {"pattern": pattern, "name_zh": _CHART_ZH[pattern],
           "direction": direction, "status": status,
           "extended": extended, "status_label": status_label,
           "pivot": round(trigger, 4) if trigger else None,
           "neckline": round(trigger, 4) if trigger else None,
           "invalidation": round(invalidation, 4) if invalidation else None,
           "dist_pct": round(dist, 2) if dist is not None else None,
           "target": round(target, 4) if target else None,
           "confirm_idx": confirm_idx}
    if extra:
        out.update(extra)
    return out


def _recent(pivots, n, max_age=120, last_age=40):
    p = [x for x in pivots if x[0] >= n - max_age]
    if not p or (n - 1) - p[-1][0] > last_age:
        return []
    return p


def _double(df, pivots, bullish):
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n)
    kinds = "LHL" if bullish else "HLH"
    for j in range(len(p) - 3, -1, -1):
        a, b, c = p[j:j + 3]
        if "".join(x[1] for x in (a, b, c)) != kinds:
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
                   neck, extreme, target, c[3], n - 1, close, closes=list(df['close'].astype(float)))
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
        if height / neck_last < 0.04:
            continue
        target = neck_last + height if inverse else neck_last - height
        return _mk("INVERSE_HEAD_SHOULDERS" if inverse else "HEAD_SHOULDERS",
                   "bullish" if inverse else "bearish",
                   neck_last, sh2, target, s[4][3], n - 1, close, closes=list(df['close'].astype(float)))
    return None


def _fit(points):
    x = np.array([q[0] for q in points], dtype=float)
    y = np.array([q[2] for q in points], dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    return slope, intercept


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
    out = []
    flat_h = abs(up1 - up0) / close <= 0.02
    flat_l = abs(lo1 - lo0) / close <= 0.02
    rising_l, falling_h = ls > 0 and not flat_l, hs < 0 and not flat_h
    converging = width1 < 0.75 * width0
    # rectangle: both boundaries flat (checked before triangles/channel)
    if flat_h and flat_l and width1 >= 0.7 * width0:
        out.append(_mk("RECTANGLE", "neutral", up1, lo1, up1 + width1,
                       confirm, n - 1, close, closes=list(df['close'].astype(float))))
        return out
    if converging:
        if flat_h and rising_l:
            out.append(_mk("ASCENDING_TRIANGLE", "bullish", up1, lo1,
                           up1 + width0, confirm, n - 1, close, closes=list(df['close'].astype(float))))
        elif flat_l and falling_h:
            out.append(_mk("DESCENDING_TRIANGLE", "bearish", lo1, up1,
                           lo1 - width0, confirm, n - 1, close, closes=list(df['close'].astype(float))))
        elif falling_h and rising_l:
            out.append(_mk("SYMMETRIC_TRIANGLE", "neutral", up1, lo1,
                           up1 + width0, confirm, n - 1, close, closes=list(df['close'].astype(float))))
        if out:
            return out
    # channel: roughly parallel boundaries, width preserved
    if abs(hs - ls) * span / close <= 0.02 and width1 >= 0.7 * width0 \
            and len(highs) >= 3 and len(lows) >= 3:
        out.append(_mk("CHANNEL", "neutral", up1, lo1, up1 + width1,
                       confirm, n - 1, close,
                       {"slope_per_bar": round(float((hs + ls) / 2), 6)},
                       closes=list(df['close'].astype(float))))
    return out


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
    if hs > 0 and ls > 0:
        return _mk("RISING_WEDGE", "bearish", lo1, up1, lo1 - w0,
                   confirm, n - 1, close, closes=closes)
    if hs < 0 and ls < 0:
        return _mk("FALLING_WEDGE", "bullish", up1, lo1, up1 + w0,
                   confirm, n - 1, close, closes=closes)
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


def evaluate_chart_patterns(df, trend_ok):
    """All chart patterns; primary = candidate/confirmed nearest trigger
    (invalidated only if nothing else). no_setup vs insufficient distinct."""
    df = _df(df)
    base = {"status": "no_setup", "primary": None, "secondary": [],
            "version": CHART_PATTERN_VERSION}
    if len(df) < MIN_BARS_PATTERN or not np.isfinite(
            df[["high", "low", "close"]].tail(MIN_BARS_PATTERN)
            .to_numpy(dtype=float)).all():
        base["status"] = "insufficient_data"
        return base
    pivots = confirmed_pivots(df)
    found = [x for x in (_double(df, pivots, True), _double(df, pivots, False),
                         _head_shoulders(df, pivots, False),
                         _head_shoulders(df, pivots, True),
                         _flag(df, pivots, True), _flag(df, pivots, False),
                         _high_tight_flag(df), _wedge(df, pivots),
                         _broadening(df, pivots), _pipe(df), _island(df))
             if x]
    found += [x for x in _triangle_channel_rectangle(df, pivots) if x]
    # dedupe same pattern keep first
    seen, uniq = set(), []
    for x in found:
        if x["pattern"] not in seen:
            seen.add(x["pattern"]); uniq.append(x)
    for x in uniq:
        x["raw_status"] = x["status"]
        x["label"] = None
        if not trend_ok and x["direction"] == "bullish" \
                and x["status"] in ("candidate", "confirmed"):
            x["status"] = "similar_not_uptrend"
            x["status_label"] = "結構相似，未處上升趨勢"
            x["label"] = "結構相似，未處上升趨勢"
        x.pop("confirm_idx", None)
    if not uniq:
        return base
    rank = {"confirmed": 0, "candidate": 1, "similar_not_uptrend": 2,
            "invalidated": 3}
    uniq.sort(key=lambda x: (rank.get(x["status"], 9),
                             abs(x["dist_pct"]) if x["dist_pct"] is not None else 999))
    return {"status": uniq[0]["status"], "primary": uniq[0],
            "secondary": uniq[1:], "version": CHART_PATTERN_VERSION}
