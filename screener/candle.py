"""Candlestick signals (muse.candle.v2), pure functions, closed bars only.

Neon review 2026-12-17: SMA50 is a macro tag, not a hard gate. Context =
short_trend (5-day return + close vs SMA10) and macro_trend (close vs
SMA50). Unified output {pattern, bias, short_trend, macro_trend,
needs_confirm} (key/name_zh/direction kept for panel compatibility);
front end filters by bias, no up/down split lists.
Volume >=1.2x prior-20 required only for engulfing, piercing, dark
cloud, morning/evening star third bar, marubozu; hesitation patterns
(doji/harami/hammer family) emit regardless, flag is informational.
Strength ladder: 1 pattern alone; 2 + context match; 3 + key level
(within 1 ATR of pivot/SR, when supplied) + volume confirmation.
No composite score: tags shown side by side, never merged.
Signals end within last 3 bars (bars_ago 0..2).
"""
from __future__ import annotations
import numpy as np
import pandas as pd

CANDLE_VERSION = "muse.candle.v2"
MIN_BARS = 55

_VOL_REQUIRED = {"bullish_engulfing", "bearish_engulfing", "piercing",
                 "dark_cloud", "morning_star", "evening_star",
                 "bullish_marubozu", "bearish_marubozu"}
_NEEDS_CONFIRM = {"doji", "hammer", "shooting_star", "inverted_hammer",
                  "hanging_man", "bullish_harami", "bearish_harami"}
_CONTINUATION = {"bullish_marubozu", "bearish_marubozu",
                 "three_white_soldiers", "three_black_crows"}


def _df(bars):
    if isinstance(bars, pd.DataFrame):
        return bars.reset_index(drop=True)
    return pd.DataFrame({k: bars.get(k) or [] for k in
                         ("open", "high", "low", "close", "volume")})


def _bar(df, i):
    o, h, l, c = (float(df[k].iloc[i]) for k in ("open", "high", "low", "close"))
    body, rng = abs(c - o), h - l
    return {"o": o, "h": h, "l": l, "c": c, "body": body, "range": rng,
            "upper": h - max(o, c), "lower": min(o, c) - l,
            "bull": c > o, "bear": c < o, "mid": (o + c) / 2}


def _trends(close, i):
    c = float(close.iloc[i])
    sma10 = float(close.iloc[i - 9:i + 1].mean())
    sma50 = float(close.iloc[i - 49:i + 1].mean())
    ret5 = c / float(close.iloc[i - 5]) - 1 if i >= 5 else 0.0
    if ret5 > 0 and c > sma10:
        short = "up"
    elif ret5 < 0 and c < sma10:
        short = "down"
    else:
        short = "sideways"
    macro = "up" if c > sma50 else "down" if c < sma50 else "flat"
    return short, macro, sma50


def _signals_at(df, i, short):
    out = []
    b = _bar(df, i)
    if b["range"] <= 0:
        return out
    p = _bar(df, i - 1) if i >= 1 else None
    p2 = _bar(df, i - 2) if i >= 2 else None
    doji = b["body"] <= 0.10 * b["range"]
    small_body = b["body"] <= b["range"] / 3 and b["body"] > 0
    if doji:
        out.append(("doji", "十字星", "neutral"))
    elif small_body and b["lower"] >= 2 * b["body"] and b["upper"] <= 0.5 * b["body"]:
        if short == "down":
            out.append(("hammer", "錘頭", "bullish"))
        elif short == "up":
            out.append(("hanging_man", "吊人", "bearish"))
    elif small_body and b["upper"] >= 2 * b["body"] and b["lower"] <= 0.3 * b["body"]:
        if short == "down":
            out.append(("inverted_hammer", "倒錘頭", "bullish"))
        elif short == "up":
            out.append(("shooting_star", "流星", "bearish"))
    # marubozu: body >=85% of range (volume gate applied by caller)
    if b["body"] / b["range"] >= 0.85 and b["body"] > 0:
        out.append(("bullish_marubozu" if b["bull"] else "bearish_marubozu",
                    "大陽燭" if b["bull"] else "大陰燭",
                    "bullish" if b["bull"] else "bearish"))
    if p and p["body"] > 0:
        if p["bear"] and b["bull"] and b["o"] <= p["c"] and b["c"] >= p["o"] \
                and b["body"] > p["body"]:
            out.append(("bullish_engulfing", "看漲吞沒", "bullish"))
        if p["bull"] and b["bear"] and b["o"] >= p["c"] and b["c"] <= p["o"] \
                and b["body"] > p["body"]:
            out.append(("bearish_engulfing", "看跌吞沒", "bearish"))
        if p["bear"] and b["bull"] and b["o"] < p["l"] and p["mid"] < b["c"] < p["o"]:
            out.append(("piercing", "刺透形態", "bullish"))
        if p["bull"] and b["bear"] and b["o"] > p["h"] and p["o"] < b["c"] < p["mid"]:
            out.append(("dark_cloud", "烏雲蓋頂", "bearish"))
        if max(b["o"], b["c"]) <= max(p["o"], p["c"]) \
                and min(b["o"], b["c"]) >= min(p["o"], p["c"]) \
                and b["body"] <= 0.5 * p["body"] and p["body"] >= 0.5 * p["range"]:
            if p["bear"]:
                out.append(("bullish_harami", "看漲孕線", "bullish"))
            elif p["bull"]:
                out.append(("bearish_harami", "看跌孕線", "bearish"))
    if p and p2:
        small = lambda x: x["body"] <= 0.3 * x["range"] if x["range"] > 0 else False
        big = lambda x: x["body"] >= 0.5 * x["range"] if x["range"] > 0 else False
        if p2["bear"] and big(p2) and small(p) and max(p["o"], p["c"]) <= p2["c"] \
                and b["bull"] and b["c"] > p2["mid"]:
            out.append(("morning_star", "早晨之星", "bullish"))
        if p2["bull"] and big(p2) and small(p) and min(p["o"], p["c"]) >= p2["c"] \
                and b["bear"] and b["c"] < p2["mid"]:
            out.append(("evening_star", "黃昏之星", "bearish"))
        bars3 = [p2, p, b]
        solid = all(x["range"] > 0 and x["body"] / x["range"] >= 0.60
                    for x in bars3)
        if solid and all(x["bull"] for x in bars3) \
                and p2["c"] < p["c"] < b["c"] \
                and p2["o"] <= p["o"] <= b["o"]:
            out.append(("three_white_soldiers", "三白兵", "bullish"))
        elif solid and all(x["bear"] for x in bars3) \
                and p2["c"] > p["c"] > b["c"] \
                and p2["o"] >= p["o"] >= b["o"]:
            out.append(("three_black_crows", "三黑鴉", "bearish"))
    return out


def _atr14(df):
    prev = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    v = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    return float(v) if pd.notna(v) and v > 0 else None


def evaluate_candles(df, key_levels=None):
    """key_levels: optional iterable of pivot/SR prices for strength 3."""
    df = _df(df)
    base = {"status": "insufficient_data", "signals": [],
            "trend_context": None, "short_trend": None, "macro_trend": None,
            "sma50": None, "version": CANDLE_VERSION}
    if len(df) < MIN_BARS:
        return base
    tail = df[["open", "high", "low", "close"]].tail(MIN_BARS)
    if not np.isfinite(tail.to_numpy(dtype=float)).all():
        return base
    close = df["close"].astype(float)
    short, macro, sma50 = _trends(close, len(df) - 1)
    vol = pd.to_numeric(df["volume"], errors="coerce")
    hi20 = float(df["high"].iloc[-20:].max())
    lo20 = float(df["low"].iloc[-20:].min())
    atr = _atr14(df)
    levels = [float(x) for x in (key_levels or [])
              if x is not None and np.isfinite(float(x))]
    signals = []
    n = len(df)
    for ago in range(3):
        i = n - 1 - ago
        s_i, m_i, _ = _trends(close, i)
        vbase = vol.iloc[i - 20:i]
        vol_confirm = bool(len(vbase) == 20 and vbase.notna().all()
                           and vbase.mean() > 0 and pd.notna(vol.iloc[i])
                           and float(vol.iloc[i]) >= 1.2 * float(vbase.mean()))
        c_i = float(close.iloc[i])
        near_level = bool(atr and levels
                          and min(abs(c_i - lv) for lv in levels) <= atr)
        for key, zh, bias in _signals_at(df, i, s_i):
            if key in _VOL_REQUIRED and not vol_confirm:
                continue
            if bias == "neutral":
                context = ago == 0 and (float(df["high"].iloc[i]) >= hi20
                                        or float(df["low"].iloc[i]) <= lo20)
            elif key in _CONTINUATION:
                context = (bias == "bullish" and s_i == "up") or \
                          (bias == "bearish" and s_i == "down")
            else:  # reversal: bullish in pullback/down, bearish after rise
                context = (bias == "bullish" and s_i == "down") or \
                          (bias == "bearish" and s_i == "up")
            strength = 1 + (1 if context else 0)
            if context and near_level and vol_confirm:
                strength = 3
            signals.append({
                "key": key, "pattern": key, "name_zh": zh,
                "direction": bias, "bias": bias,
                "short_trend": s_i, "macro_trend": m_i,
                "needs_confirm": key in _NEEDS_CONFIRM,
                "bars_ago": ago, "strength": strength,
                "volume_confirm": vol_confirm,
                "near_key_level": near_level})
    signals.sort(key=lambda s: (s["bars_ago"], -s["strength"], s["key"]))
    return {"status": "ok", "signals": signals,
            "trend_context": {"up": "uptrend", "down": "downtrend"}.get(macro, "flat"),
            "short_trend": short, "macro_trend": macro,
            "sma50": round(sma50, 4), "version": CANDLE_VERSION}
