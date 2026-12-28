"""Shared pattern contract: levels, status, quality, RR. Quality is geometric fit only; RR descriptive, unknown never coerced."""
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


def _clamp01(x):
    return max(0.0, min(1.0, float(x)))


def quality_score(fit_error, structure, confirm_age):
    geo = _clamp01(1 - fit_error / 0.10) if fit_error is not None else 0.60
    struct = _clamp01(structure) if structure is not None else 0.50
    rec = 1 - 0.5 * min(max(confirm_age or 0, 0), 40) / 40
    score = round(100 * (0.5 * geo + 0.3 * struct + 0.2 * rec))
    return score, {"geometry": round(geo, 3), "structure": round(struct, 3),
                   "recency": round(rec, 3)}


def risk_reward(direction, entry, stop, target, status5):
    out = {"rr": None, "status": "unknown", "reason": None,
           "entry": round(entry, 4) if entry else None,
           "stop": round(stop, 4) if stop else None,
           "target": round(target, 4) if target else None,
           "risk_pct": None, "reward_pct": None,
           "basis": "descriptive_levels_not_advice"}
    if status5 in ("extended", "expired"):
        out["reason"] = f"status_{status5}"; return out
    if direction not in ("bullish", "bearish"):
        out["reason"] = "direction_undetermined"; return out
    if not entry or not stop:
        out["reason"] = "missing_entry_or_stop"; return out
    if not target:
        out["reason"] = "missing_target"; return out
    if direction == "bullish":
        risk, reward = entry - stop, target - entry
    else:
        risk, reward = stop - entry, entry - target
    if risk <= 0:
        out["reason"] = "nonpositive_risk"; return out
    if reward <= 0:
        out["reason"] = "nonpositive_reward"; return out
    out["risk_pct"] = round(risk / entry * 100, 3)
    out["reward_pct"] = round(reward / entry * 100, 3)
    if risk / entry < 0.0025 or risk / entry > 0.25 \
            or reward / entry > 1.0 or reward / risk > 10:
        out["reason"] = "unreasonable_levels"; return out
    out.update(rr=round(reward / risk, 3), status="ok", reason=None)
    return out


def status5_from(legacy, extended, cross_age, level_pattern=False):
    if legacy == "invalidated":
        return "expired"
    if level_pattern:
        return "forming"  # level holding (candidate/confirmed legacy)
    if legacy == "candidate":
        return "forming"
    if legacy == "confirmed":
        if extended:
            return "extended"
        if cross_age is not None and cross_age > 10:
            return "expired"
        if cross_age is not None and cross_age <= 2:
            return "just_breakout"
        return "confirmed"
    return legacy


CHART_PATTERN_VERSION = "muse.chart_patterns.v4"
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
    "TRIPLE_TOP": "三重頂", "TRIPLE_BOTTOM": "三重底",
    "MULTIPLE_TOP": "多重頂", "MULTIPLE_BOTTOM": "多重底",
    "INVERSE_CUP_HANDLE": "倒杯柄（熊市杯）",
    "ROUNDING_BOTTOM": "圓底", "ROUNDING_TOP": "圓頂",
    "HORIZONTAL_SUPPORT": "水平支撐", "HORIZONTAL_RESISTANCE": "水平阻力",
    "TL_SUPPORT": "趨勢線支撐", "TL_RESISTANCE": "趨勢線阻力",
    "CHANNEL_UP": "上升通道", "CHANNEL_DOWN": "下降通道",
    "SYMMETRIC_TRIANGLE_BULLISH": "對稱三角形（上升背景）",
    "SYMMETRIC_TRIANGLE_BEARISH": "對稱三角形（下降背景）",
    "WEDGE": "楔形",
    "BULL_PENNANT": "牛三角旗", "BEAR_PENNANT": "熊三角旗",
    "DIAMOND_TOP": "菱形頂", "DIAMOND_BOTTOM": "菱形底",
    "HORN_TOP": "角狀頂", "HORN_BOTTOM": "角狀底",
    "ASCENDING_SCALLOP": "上升扇貝", "DESCENDING_SCALLOP": "下降扇貝",
    "WOLFE_WAVE_BULLISH": "Wolfe Wave（看漲）",
    "WOLFE_WAVE_BEARISH": "Wolfe Wave（看跌）",
    "BARR_TOP": "Bump-and-Run 頂", "BARR_BOTTOM": "Bump-and-Run 底",
    "BROADENING_RIGHT_ANGLED_ASCENDING": "擴散直角上升",
    "BROADENING_RIGHT_ANGLED_DESCENDING": "擴散直角下降",
    "BROADENING_WEDGE_ASCENDING": "擴散楔形上升",
    "BROADENING_WEDGE_DESCENDING": "擴散楔形下降",
    "COMPLEX_HEAD_SHOULDERS": "複雜頭肩頂",
    "COMPLEX_INVERSE_HEAD_SHOULDERS": "複雜頭肩底",
    "ABCD_BULLISH": "ABCD（看漲）", "ABCD_BEARISH": "ABCD（看跌）",
    "GARTLEY_BULLISH": "Gartley（看漲）", "GARTLEY_BEARISH": "Gartley（看跌）",
    "BAT_BULLISH": "Bat（看漲）", "BAT_BEARISH": "Bat（看跌）",
    "BUTTERFLY_BULLISH": "Butterfly（看漲）",
    "BUTTERFLY_BEARISH": "Butterfly（看跌）",
    "CRAB_BULLISH": "Crab（看漲）", "CRAB_BEARISH": "Crab（看跌）",
    "CUP_HANDLE": "杯柄", "VCP": "VCP",
}



def _mk(pattern, direction, trigger, invalidation, target, confirm_idx,
        last_idx, close, extra=None, closes=None):
    """Assemble pattern dict + status. trigger = breakout level in
    direction (for neutral, upper boundary; lower = invalidation).

    Status is a MONOTONIC state machine over closes after
    confirm_idx (the bar the formation became knowable):
    candidate -> confirmed (trigger crossed) -> invalidated
    (invalidation crossed), and candidate -> invalidated directly.
    Judging only the last close resurrected patterns: a breakout
    that dipped through invalidation and recovered read
    "confirmed" again, and a candidate that broke invalidation
    and recovered read "candidate" again. Once invalidated, always
    invalidated; once confirmed, a pullback inside the range does
    not demote it back to candidate. Neutral patterns take the
    direction of the FIRST boundary crossed; crossing the opposite
    boundary afterwards invalidates instead of flipping direction.
    Level patterns (S/R zones) keep last-close candidate/confirmed
    semantics (trigger is the zone edge, not a breakout) but their
    invalidation is likewise monotonic.
    Current-pattern gates: crossing >10 bars ago is stale
    (status5 expired); a still-candidate pattern >12% from trigger
    is not actionable -> None."""
    trigger = float(trigger) if trigger else None
    invalidation = float(invalidation) if invalidation else None
    target = float(target) if target else None
    close = float(close)
    if not trigger or not invalidation or not math.isfinite(close):
        return None
    extra = dict(extra or {})
    level_pattern = bool(extra.pop("level_pattern", False))
    dist = (close / trigger - 1) * 100
    stale_cross = False
    cross_age = None
    status = None
    if closes is not None and confirm_idx is not None:
        start = max(int(confirm_idx) + 1, 0)
        seq = []
        for i in range(start, len(closes)):
            c = closes[i]
            if c is not None and math.isfinite(float(c)):
                seq.append((i, float(c)))
        def first(pred):
            for i, c in seq:
                if pred(c):
                    return i
            return None
        if direction == "bullish":
            trig_i = first(lambda c: c > trigger)
            inv_i = first(lambda c: c <= invalidation)
            if level_pattern:
                if inv_i is not None:
                    status, cross_age = "invalidated", last_idx - inv_i
            elif inv_i is not None:
                # invalidation before OR after the trigger: dead
                status, cross_age = "invalidated", last_idx - inv_i
            if status is None and not level_pattern \
                    and trig_i is not None:
                status, cross_age = "confirmed", last_idx - trig_i
        elif direction == "bearish":
            trig_i = first(lambda c: c < trigger)
            inv_i = first(lambda c: c >= invalidation)
            if level_pattern:
                if inv_i is not None:
                    status, cross_age = "invalidated", last_idx - inv_i
            elif inv_i is not None:
                status, cross_age = "invalidated", last_idx - inv_i
            if status is None and not level_pattern \
                    and trig_i is not None:
                status, cross_age = "confirmed", last_idx - trig_i
        else:  # neutral two-sided
            up_i = first(lambda c: c > trigger)
            dn_i = first(lambda c: c < invalidation)
            if up_i is not None and (dn_i is None or up_i < dn_i):
                direction = "bullish"
                if dn_i is not None:
                    status, cross_age = "invalidated", last_idx - dn_i
                else:
                    status, cross_age = "confirmed", last_idx - up_i
            elif dn_i is not None:
                direction = "bearish"
                dist = (close / invalidation - 1) * 100
                if target is not None:
                    target = invalidation - (target - trigger)
                trigger, invalidation = invalidation, trigger
                if up_i is not None:
                    status, cross_age = "invalidated", last_idx - up_i
                else:
                    status, cross_age = "confirmed", last_idx - dn_i
        if cross_age is not None and cross_age > 10:
            stale_cross = True
    if status is None:
        # No post-confirm crossing (or no closes supplied): last
        # close decides candidate vs the boundary it sits beyond.
        if direction == "bullish":
            status = ("confirmed" if close > trigger else
                      "invalidated" if close <= invalidation
                      else "candidate")
        elif direction == "bearish":
            status = ("confirmed" if close < trigger else
                      "invalidated" if close >= invalidation
                      else "candidate")
        else:
            if close > trigger:
                status, direction = "confirmed", "bullish"
            elif close < invalidation:
                status, direction = "confirmed", "bearish"
                dist = (close / invalidation - 1) * 100
                if target is not None:
                    target = invalidation - (target - trigger)
                trigger, invalidation = invalidation, trigger
            else:
                status = "candidate"
    if status == "candidate" and closes is not None:
        near = abs(dist)
        if direction == "neutral":
            near = min(near, abs((close / invalidation - 1) * 100))
        if near > 12:
            return None
    # Target floor: measured-move targets that are non-positive, on the
    # wrong side of the trigger, or >100% away are not meaningful -> null
    # (panel shows —). Detection itself is kept.
    if target is not None:
        if target <= 0 or not trigger or abs(target / trigger - 1) > 1.0 \
                or (direction == "bullish" and target <= trigger) \
                or (direction == "bearish" and target >= trigger):
            target = None
    # Extended: confirmed and currently >5% past trigger in the
    # breakout direction (a pullback back inside is confirmed but
    # not extended). Status stays confirmed; label flags extension.
    extended = bool(status == "confirmed" and dist is not None
                    and ((direction == "bullish" and dist > 5)
                         or (direction == "bearish" and dist < -5)))
    status_label = {"confirmed": "已延伸" if extended else "已確認",
                    "candidate": "候選", "invalidated": "已失效"}[status]
    fit_error = extra.pop("fit_error", None)
    structure = extra.pop("structure", None)
    if structure is None and trigger and invalidation:
        structure = min(1.0, abs(trigger - invalidation) / trigger / 0.20)
    status5 = status5_from(status, extended, cross_age, level_pattern)
    if stale_cross and not level_pattern \
            and status in ("confirmed", "invalidated"):
        status5 = "expired"
    q, qcomp = quality_score(fit_error, structure,
                             last_idx - confirm_idx if confirm_idx is not None else 0)
    entry = close if (level_pattern or status5 != "forming") else trigger
    out = {"pattern": pattern, "name_zh": _CHART_ZH[pattern],
           "direction": direction, "status": status,
           "status5": status5,
           "extended": extended, "status_label": status_label,
           "pivot": round(trigger, 4) if trigger else None,
           "trigger": round(trigger, 4) if trigger else None,
           "neckline": round(trigger, 4) if trigger else None,
           "invalidation": round(invalidation, 4) if invalidation else None,
           "stop": round(invalidation, 4) if invalidation else None,
           "dist_pct": round(dist, 2) if dist is not None else None,
           "target": round(target, 4) if target else None,
           "quality_score": q, "quality_components": qcomp,
           "quality_basis": ("fit_quality_not_probability" if fit_error is not None
                             else "partial_fit_quality_not_probability"),
           "breakout_age_bars": cross_age,
           "expired_reason": ("stale_crossing_gt_10_bars"
                              if stale_cross and not level_pattern
                              else "invalidated" if status == "invalidated"
                              else None),
           "rr": risk_reward(direction, entry, invalidation, target, status5),
           "confirm_idx": confirm_idx}
    out.update(extra)
    return out


def _recent(pivots, n, max_age=120, last_age=40):
    p = [x for x in pivots if x[0] >= n - max_age]
    if not p or (n - 1) - p[-1][0] > last_age:
        return []
    return p


def _fit(points):
    x = np.array([q[0] for q in points], dtype=float)
    y = np.array([q[2] for q in points], dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    return slope, intercept

__all__ = ["PATTERN_VERSION","MIN_BARS_PATTERN","MIN_BARS_BREAKOUT","CHART_PATTERN_VERSION","quality_score","risk_reward","status5_from"]
