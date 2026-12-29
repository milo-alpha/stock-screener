"""Multi-timeframe pattern scan + RR selection (muse.pattern_engine.v1).

Daily bars are the only source series. Weekly (ISO week) and monthly
(calendar month) bars are aggregated from daily OHLCV; the final,
still-open period bucket is EXCLUDED from pattern detection (FSD §3.2:
unfinished weekly/monthly bars are display-only) and reported as
incomplete_period_excluded. Intraday 1H/4H are unavailable: no intraday
source is connected and none is scraped.

All detectors are lookahead-free: confirmed pivots only (a pivot at bar i
is known at i+right), breakout crossings evaluated only after pivot
confirmation, rounding fits use bars up to the last bar with no
back-dated breakout. Quality = geometric fit quality, not probability.
RR = descriptive arithmetic on stated levels, not advice.
"""
from __future__ import annotations

import copy
from collections import Counter
from datetime import date

import pandas as pd

from . import patterns as P

PATTERN_ENGINE_VERSION = "muse.pattern_engine.v1"
TIMEFRAMES = ("daily", "weekly", "monthly")
STATUSES = ("forming", "just_breakout", "confirmed", "extended", "expired")
ACTIVE_STATUSES = ("forming", "just_breakout", "confirmed")

DEFINITIONS = {
    "status": {
        "forming": "geometry present, trigger not yet crossed",
        "just_breakout": "first close beyond trigger within last 3 bars "
                         "(crossing age <=2), after pivot confirmation",
        "confirmed": "close beyond trigger, crossing age 3-10 bars, "
                     "not extended",
        "extended": "confirmed but >5% past trigger; RR unknown",
        "expired": "invalidated, or crossing >10 bars ago (stale)",
        "level_patterns": "HORIZONTAL/TL support/resistance are "
                          "level-holding: forming while the level holds, "
                          "expired once closed through",
    },
    "quality_score": "0-100 geometric fit quality only (50% symmetry/"
                     "residual fit, 30% structure height/touches, 20% "
                     "recency). NOT a win probability or expected return. "
                     "quality_basis flags partial when a legacy detector "
                     "supplies no fit error.",
    "rr": "long (target-entry)/(entry-stop); short/bearish "
          "(entry-target)/(stop-entry). Entry = trigger while forming, "
          "last close once just_breakout/confirmed (level patterns: last "
          "close). Unknown when target/stop/entry missing, direction "
          "undetermined (neutral forming), status extended/expired, risk "
          "or reward non-positive, risk <0.25% or >25% of entry, reward "
          ">100% of entry, or RR >10. Descriptive, not advice.",
    "best_active": "active (forming/just_breakout/confirmed) pattern with "
                   "known RR, ranked just_breakout/confirmed before "
                   "forming, then quality_score, then RR. best_rr is the "
                   "maximum-RR active pattern separately (not the same "
                   "selection).",
    "timeframes": "weekly = ISO week, monthly = calendar month, "
                  "aggregated from daily bars; final incomplete period "
                  "excluded from detection. Monthly/weekly pivot "
                  "confirmation is 2 bars (daily 3) and minimum bars "
                  "20/40 (daily 60), so long-window detectors (cup, "
                  "rounding) rarely fire monthly.",
    "intraday": "1H/4H unavailable: no intraday source connected; "
                "not scraped, not fabricated.",
    "overlap": "Detectors overlap by design (e.g. horizontal S/R beside "
               "a rectangle); counts are signal counts, not mutually "
               "exclusive classifications. Exception: multiple > triple "
               "> double top/bottom suppression. Generic WEDGE and "
               "CHANNEL are aliases of rising/falling wedge and "
               "channel up/down/flat, not separate detectors.",
}


def aggregate_bars(bars, timeframe):
    """Daily bars dict -> aggregated bars dict for weekly/monthly.

    Returns {dates, open, high, low, close, volume, bars_in_period,
    incomplete_period_excluded}. The last bucket is always treated as
    incomplete (the period may still gain daily bars) and excluded.
    Volume sums known values; None only if every day is missing."""
    if timeframe == "daily":
        return {**{k: list(bars.get(k) or []) for k in
                   ("dates", "open", "high", "low", "close", "volume")},
                "bars_in_period": [1] * len(bars.get("dates") or []),
                "incomplete_period_excluded": None}
    buckets = {}
    order = []
    for i, dstr in enumerate(bars.get("dates") or []):
        try:
            d = date.fromisoformat(dstr)
        except Exception:
            continue
        if timeframe == "weekly":
            iso = d.isocalendar()
            key = (iso[0], iso[1])
        elif timeframe == "monthly":
            key = (d.year, d.month)
        else:
            raise ValueError(f"unknown timeframe {timeframe}")
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(i)
    incomplete = None
    if order:
        last_key = order.pop()
        idx = buckets[last_key]
        incomplete = {"period": str(last_key),
                      "last_daily_date": bars["dates"][idx[-1]],
                      "daily_bars_so_far": len(idx)}
    out = {"dates": [], "open": [], "high": [], "low": [], "close": [],
           "volume": [], "bars_in_period": [],
           "incomplete_period_excluded": incomplete}
    for key in order:
        idx = buckets[key]
        def vals(field):
            return [bars[field][i] for i in idx
                    if bars.get(field) and bars[field][i] is not None]
        opens, highs, lows = vals("open"), vals("high"), vals("low")
        closes, vols = vals("close"), vals("volume")
        if not closes:
            continue
        out["dates"].append(bars["dates"][idx[-1]])
        out["open"].append(opens[0] if opens else closes[0])
        out["high"].append(max(highs) if highs else max(closes))
        out["low"].append(min(lows) if lows else min(closes))
        out["close"].append(closes[-1])
        out["volume"].append(sum(vols) if vols else None)
        out["bars_in_period"].append(len(idx))
    return out


def _df(bars):
    return pd.DataFrame({k: bars.get(k) or [] for k in
                         ("open", "high", "low", "close", "volume")})


def _unify_vcp_cup(pat, timeframe):
    if not pat or not pat.get("pattern"):
        return None
    return {"pattern": pat["pattern"], "name_zh": pat["pattern"],
            "direction": "bullish", "timeframe": timeframe,
            "status": pat.get("raw_state") or pat.get("state"),
            "status5": pat.get("status"),
            "trigger": pat.get("trigger"), "pivot": pat.get("pivot"),
            "invalidation": pat.get("invalidation"),
            "stop": pat.get("invalidation"), "target": pat.get("target"),
            "dist_pct": pat.get("dist_pct"),
            "quality_score": pat.get("quality_score"),
            "quality_components": pat.get("quality_components"),
            "quality_basis": pat.get("quality_basis"),
            "breakout_age_bars": pat.get("breakout_age_bars"),
            "rr": pat.get("rr"), "legacy_state": pat.get("state"),
            "trend_gate": pat.get("trend_gate")}


def select_best(patterns):
    """(best_active, best_rr) among active patterns with known RR."""
    active = [x for x in patterns
              if x.get("status5") in ACTIVE_STATUSES
              and (x.get("rr") or {}).get("rr") is not None]
    if not active:
        return None, None
    rank = {"just_breakout": 0, "confirmed": 1, "forming": 2}
    best_active = sorted(
        active, key=lambda x: (rank[x["status5"]],
                               -(x.get("quality_score") or 0),
                               -x["rr"]["rr"]))[0]
    best_rr = max(active, key=lambda x: x["rr"]["rr"])
    return best_active, best_rr


def evaluate_timeframe(bars, timeframe, trend_ok=True,
                       daily_chart=None, daily_pat=None):
    agg = aggregate_bars(bars, timeframe)
    df = _df(agg)
    if timeframe == "daily" and daily_chart is not None:
        chart = copy.deepcopy(daily_chart)
        pat = daily_pat
    else:
        # Trend gate (Minervini daily) applies to daily only; weekly/
        # monthly bullish patterns are not relabelled similar_not_uptrend.
        chart = P.evaluate_chart_patterns(
            df, trend_ok if timeframe == "daily" else True,
            timeframe=timeframe)
        pat = P.evaluate_pattern(
            df, trend_ok if timeframe == "daily" else True,
            timeframe=timeframe)
    patterns = []
    for x in ([chart["primary"]] if chart.get("primary") else []) \
            + list(chart.get("secondary") or []):
        x = dict(x)
        x["timeframe"] = timeframe
        patterns.append(x)
    unified = _unify_vcp_cup(pat, timeframe)
    if unified:
        patterns.append(unified)
    rank = {"just_breakout": 0, "confirmed": 1, "forming": 2,
            "extended": 3, "expired": 4}
    patterns.sort(key=lambda x: (rank.get(x.get("status5"), 9),
                                 -(x.get("quality_score") or 0)))
    best_active, best_rr = select_best(patterns)
    counts = Counter(f"{x['pattern']}:{x['status5']}" for x in patterns)
    return {
        "timeframe": timeframe,
        "status": chart.get("status"),
        "bars": len(agg["dates"]),
        "last_bar_date": agg["dates"][-1] if agg["dates"] else None,
        "incomplete_period_excluded": agg["incomplete_period_excluded"],
        "patterns": patterns,
        "best_active": best_active,
        "best_rr": best_rr,
        "counts": dict(sorted(counts.items())),
    }


def evaluate_timeframes(bars, trend_ok=True, daily_chart=None,
                        daily_pat=None):
    tfs = {tf: evaluate_timeframe(bars, tf, trend_ok, daily_chart,
                                  daily_pat)
           for tf in TIMEFRAMES}
    all_patterns = [x for tf in TIMEFRAMES for x in tfs[tf]["patterns"]]
    best_active, best_rr = select_best(all_patterns)
    return {
        "version": PATTERN_ENGINE_VERSION,
        "timeframes": tfs,
        "best_active": best_active,
        "best_rr": best_rr,
        "intraday": {"1H": "unavailable_no_source",
                     "4H": "unavailable_no_source",
                     "note": DEFINITIONS["intraday"]},
    }


def compact_pattern_scan(evaluated):
    """Scan-row sized summary (full detail lives in pattern-scan.json)."""
    return {
        "version": PATTERN_ENGINE_VERSION,
        "best_active": evaluated["best_active"],
        "best_rr": evaluated["best_rr"],
        "counts_by_timeframe": {
            tf: evaluated["timeframes"][tf]["counts"] for tf in TIMEFRAMES},
        "last_bar_date_by_timeframe": {
            tf: evaluated["timeframes"][tf]["last_bar_date"]
            for tf in TIMEFRAMES},
        "intraday": evaluated["intraday"],
    }


def build_pattern_scan(bars_map, constituents, as_of=None,
                       trend_ok_map=None):
    """Full export: counts per pattern x timeframe x status5 + per-stock
    patterns and best/active RR. constituents: [{symbol,name,sector,
    indices}]. Descriptive only, not advice."""
    trend_ok_map = trend_ok_map or {}
    rows = []
    nested = {tf: {} for tf in TIMEFRAMES}
    totals = Counter()
    for c in constituents:
        symbol = c["symbol"]
        bars = bars_map.get(symbol) or {}
        ev = evaluate_timeframes(bars, trend_ok_map.get(symbol, True))
        for tf in TIMEFRAMES:
            for x in ev["timeframes"][tf]["patterns"]:
                nested[tf].setdefault(x["pattern"], Counter())[
                    x["status5"]] += 1
                totals[f"{tf}:{x['pattern']}:{x['status5']}"] += 1
        rows.append({
            "symbol": symbol, "name": c.get("name"),
            "sector": c.get("sector"), "indices": c.get("indices", []),
            "close": (bars.get("close") or [None])[-1],
            "last_daily_date": (bars.get("dates") or [None])[-1],
            "timeframes": {
                tf: {k: ev["timeframes"][tf][k] for k in
                     ("status", "bars", "last_bar_date",
                      "incomplete_period_excluded", "patterns",
                      "best_active", "best_rr", "counts")}
                for tf in TIMEFRAMES},
            "best_active": ev["best_active"],
            "best_rr": ev["best_rr"],
        })
    counts_nested = {
        tf: {pat: {st: nested[tf][pat].get(st, 0) for st in STATUSES
                   if nested[tf][pat].get(st, 0)}
             for pat in sorted(nested[tf])}
        for tf in TIMEFRAMES}
    return {
        "version": PATTERN_ENGINE_VERSION,
        "chart_pattern_version": P.CHART_PATTERN_VERSION,
        "pattern_version": P.PATTERN_VERSION,
        "as_of": as_of,
        "universe_count": len(constituents),
        "bars_available": sum(1 for c in constituents
                              if bars_map.get(c["symbol"])),
        "definitions": DEFINITIONS,
        "intraday": {"1H": "unavailable_no_source",
                     "4H": "unavailable_no_source",
                     "note": DEFINITIONS["intraday"]},
        "counts_pattern_timeframe_status": counts_nested,
        "counts_flat": dict(sorted(totals.items())),
        "stocks_with_best_active": sum(1 for r in rows if r["best_active"]),
        "rows": rows,
        "disclaimer": "Descriptive pattern geometry and level arithmetic "
                      "only; detectors unvalidated, quality is fit not "
                      "probability, RR is not advice or a recommendation.",
    }
