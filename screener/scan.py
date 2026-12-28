"""Phase 1 scan orchestration + JSON/Markdown report (FSD v3.3.2)."""
from __future__ import annotations
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from . import data as D
from . import rules as R
from .edgar import eps_growth_c, annual_a
from . import patterns as P
from . import pattern_engine as PE
from . import candle as CD
from . import sentiment_fetch as SENT_FETCH
from . import sentiment_replica as SENT_REPLICA
from . import events as EV
import pandas as pd, statistics
from datetime import date as _date

log = logging.getLogger(__name__)


def finviz_url(symbol):
    """External Finviz link only (no scraping)."""
    return f"https://finviz.com/quote.ashx?t={symbol}"


def spark20(closes):
    """Last 20 closes rounded to 2dp; None entries dropped, [] if no data."""
    vals = [round(float(c), 2) for c in closes[-20:] if c is not None]
    return vals


def _liquidity(bars):
    c, v = bars["close"], bars["volume"]
    if len(c) < 20:
        return None
    vals = [c[i] * v[i] for i in range(len(c) - 20, len(c))
            if c[i] is not None and v[i] is not None]
    if len(vals) < 20:
        return None
    return sum(vals) / 20


def volume_ratio50(bars):
    v=bars.get("volume") or []
    if len(v)<51 or v[-1] is None: return None
    base=[x for x in v[-51:-1] if x is not None]
    if len(base)<50 or sum(base)<=0: return None
    return round(float(v[-1])/(sum(base)/50),3)

def s_modes(bars, pat_internal, base_rule):
    """Three S modes §6.1. pat_internal has state/pivot/confirmed_idx/confirm_vol_ratio."""
    st=pat_internal.get("state"); close=bars["close"][-1] if bars["close"] else None
    piv=pat_internal.get("pivot"); inv=pat_internal.get("invalidation")
    # pattern mode
    if st=="insufficient_data": pm=("unknown","insufficient_data")
    elif st=="no_setup" or piv is None: pm=("unknown","no_pivot_data")
    elif st=="similar_not_uptrend": pm=("unknown","trend_gate_not_met")
    elif st=="confirmed": pm=("pass",None)
    elif st=="weak_breakout": pm=("fail","volume_below_1.4")
    else: pm=("fail",f"pattern_state_{st}")
    # recent_breakout: confirmed within 5 trading days incl confirmed day
    ci=pat_internal.get("confirmed_idx"); last=len(bars["close"])-1
    if st=="insufficient_data": rb=("unknown","insufficient_data")
    elif ci is None: rb=("fail","no_confirmed_event") if piv is not None else ("unknown","no_pivot_data")
    elif last-ci>4: rb=("fail","event_expired_gt_5d")
    elif close is None or piv is None: rb=("unknown","missing_close_or_pivot")
    elif close<piv: rb=("fail","close_below_pivot")
    elif inv is not None and close<=inv: rb=("fail","invalidated")
    elif (pat_internal.get("confirm_vol_ratio") or 0)<1.4: rb=("fail","confirm_volume_below_1.4")
    else: rb=("pass",None)
    return {"base_high":{"status":base_rule["status"],"reason":base_rule.get("reason")},
            "pattern":{"status":pm[0],"reason":pm[1]},
            "recent_breakout":{"status":rb[0],"reason":rb[1],
              "confirmedAgeTradingDays":(last-ci if ci is not None else None),
              "confirmVolRatio":pat_internal.get("confirm_vol_ratio")}}

def catalyst_proxy(filings8k, as_of, window_days=30):
    """Recent 8-K flag. Verified filing event, not proof of catalyst; does not pass N alone."""
    if not filings8k or not as_of: return {"recent8k":False,"latest":None,"windowDays":window_days}
    ref=_date.fromisoformat(as_of); latest=None
    for f in filings8k:
        try: d=_date.fromisoformat(f["filingDate"])
        except Exception: continue
        if 0<=(ref-d).days<=window_days:
            latest={**f,"daysAgo":(ref-d).days,
                    "source":"SEC EDGAR submissions (8-K)",
                    "label":"8-K 催化代理（已核實申報事件，非催化證明）"}
            break
    return {"recent8k":latest is not None,"latest":latest,"windowDays":window_days}

def mover_fields(bars):
    """異動股 per-row fields from last two bars; None when unavailable (never faked)."""
    def last(k, i=-1):
        v = bars.get(k) or []
        return v[i] if len(v) >= abs(i) and v[i] is not None else None
    close, prev = last("close"), last("close", -2)
    op, hi, lo, vol = last("open"), last("high"), last("low"), last("volume")
    pct = lambda a, b: round((a / b - 1) * 100, 2) if a is not None and b else None
    return {
        "dayChangePct": pct(close, prev),
        "gapPct": pct(op, prev),
        "rangePct": round((hi - lo) / prev * 100, 2)
                    if hi is not None and lo is not None and prev else None,
        "dollarVolume": round(close * vol, 2)
                        if close is not None and vol is not None else None,
    }


def movers(results, n=10):
    """異動股 rankings: gainers/losers/volume surge/gap up/down/near-pivot movers."""
    def row(r):
        return {"symbol": r["symbol"], "name": r["name"], "sector": r["sector"],
                "indices": r.get("indices", []),
                "close": r["close"], "rs": r["rs"]["rating"] if r["rs"] else None,
                "dayChangePct": r.get("dayChangePct"), "gapPct": r.get("gapPct"),
                "rangePct": r.get("rangePct"), "dollarVolume": r.get("dollarVolume"),
                "volumeRatio50": r.get("volumeRatio50"),
                "distToPivotPct": (r["pat"].get("dist_pct")
                                   if r.get("pat") else None)}
    def top(key, reverse=True, pool=None):
        pool = results if pool is None else pool
        xs = [r for r in pool if r.get(key) is not None]
        xs.sort(key=lambda r: r[key], reverse=reverse)
        return [row(r) for r in xs[:n]]
    near = [r for r in results if r.get("pat", {}).get("dist_pct") is not None
            and abs(r["pat"]["dist_pct"]) <= 3.0
            and r.get("dayChangePct") is not None]
    near.sort(key=lambda r: -abs(r["dayChangePct"]))
    return {
        "topGainers": top("dayChangePct"),
        "topLosers": top("dayChangePct", reverse=False),
        "volumeSurge": top("volumeRatio50"),
        "gapUp": top("gapPct"),
        "gapDown": top("gapPct", reverse=False),
        "nearPivotMovers": [row(r) for r in near[:n]],
        "coverage": {k: sum(1 for r in results if r.get(k) is not None)
                     for k in ("dayChangePct", "gapPct", "rangePct", "dollarVolume")},
    }


def rankings(results):
    def row(r,extra=None):
        d={"symbol":r["symbol"],"name":r["name"],"sector":r["sector"],
           "indices":r.get("indices",[]),"close":r["close"],
           "rs":r["rs"]["rating"] if r["rs"] else None,"volumeRatio50":r.get("volumeRatio50")}
        if extra: d.update(extra(r))
        return d
    top_rs=sorted([r for r in results if r["rs"]],key=lambda r:-r["rs"]["rating"])[:10]
    mv=[r for r in results if r["minervini"]["status"]=="pass" and r["pat"].get("dist_pct") is not None]
    # nearest pivot among Minervini pass: use base_high pivot distance if no pattern dist
    def dist(r):
        if r["pat"].get("dist_pct") is not None: return r["pat"]["dist_pct"]
        ev=r["can_slim"]["evidence"].get("S") or {}
        return round((r["close"]/ev["pivot_H_t"]-1)*100,2) if ev.get("pivot_H_t") and r["close"] else None
    mv_all=[r for r in results if r["minervini"]["status"]=="pass" and dist(r) is not None]
    mv_all.sort(key=lambda r:abs(dist(r)))
    vol=sorted([r for r in results if r.get("volumeRatio50") is not None],
               key=lambda r:-r["volumeRatio50"])[:10]
    sectors={}
    for r in results:
        if r["sector"] and r["rs"]: sectors.setdefault(r["sector"],[]).append(r)
    sector_strength=sorted(
      [{"sector":k,"count":len(v),"medianRs":statistics.median([x["rs"]["rating"] for x in v]),
        "minerviniPass":sum(1 for x in v if x["minervini"]["status"]=="pass")}
       for k,v in sectors.items()],key=lambda x:-x["medianRs"])
    return {"top10ByRs":[row(r) for r in top_rs],
            "top10MinerviniNearestPivot":[row(r,lambda r:{"distToPivotPct":dist(r)}) for r in mv_all[:10]],
            "top10VolumeRatio":[row(r) for r in vol],
            "sectorStrength":sector_strength}


INDEX_DEFS = [("SPX", "S&P 500", "^GSPC"), ("NASDAQ", "NASDAQ", "^IXIC"),
              ("DJI", "Dow Jones", "^DJI"), ("VIX", "VIX", "^VIX"),
              ("DXY", "US Dollar Index", "DX-Y.NYB")]


def index_card(key, name, symbol, bars, as_of=None):
    """Index card aligned to scan asOf (last bar on/before asOf; never future)."""
    if not bars or not bars.get("dates") or not bars.get("close"):
        return {"key": key, "name": name, "symbol": symbol, "close": None,
                "dayChange": None, "dayChangePct": None, "spark20": [],
                "date": None, "source": "Yahoo Finance chart API",
                "status": "missing"}
    pairs = [(d, c) for d, c in zip(bars["dates"], bars["close"])
             if c is not None and (as_of is None or d <= as_of)]
    if not pairs:
        return {"key": key, "name": name, "symbol": symbol, "close": None,
                "dayChange": None, "dayChangePct": None, "spark20": [],
                "date": None, "source": "Yahoo Finance chart API",
                "status": "missing_on_or_before_asOf"}
    closes = [c for _, c in pairs]
    close, prev = closes[-1], closes[-2] if len(closes) >= 2 else None
    return {"key": key, "name": name, "symbol": symbol,
            "close": round(float(close), 2),
            "dayChange": round(float(close - prev), 2) if prev is not None else None,
            "dayChangePct": round((close / prev - 1) * 100, 2) if prev else None,
            "spark20": spark20(closes), "date": pairs[-1][0],
            "source": "Yahoo Finance chart API",
            "status": "ok" if pairs[-1][0] == as_of else "stale_vs_asOf"}


def sector_heatmap(results):
    """Per-GICS-sector median day change + count + median Muse RS, desc by change."""
    by = {}
    for r in results:
        if r.get("sector"):
            by.setdefault(r["sector"], []).append(r)
    out = []
    for sector, rows in by.items():
        chgs = [r["dayChangePct"] for r in rows if r.get("dayChangePct") is not None]
        rss = [r["rs"]["rating"] for r in rows if r.get("rs")]
        out.append({"sector": sector, "count": len(rows),
                    "changeCount": len(chgs),
                    "medianDayChangePct": round(statistics.median(chgs), 2) if chgs else None,
                    "medianRs": statistics.median(rss) if rss else None,
                    "advancers": sum(1 for x in chgs if x > 0),
                    "decliners": sum(1 for x in chgs if x < 0)})
    out.sort(key=lambda x: (x["medianDayChangePct"] is None,
                            -(x["medianDayChangePct"] or 0)))
    return out


def quick_screener(results, pat_counts):
    """快速篩選 counts. I enforced (i.public_13f_broadening.v1,
    Karlos-directed 2026-12-22, promotion gate unmet) once pinned.
    Counts derive from the canonical rules.can_slim_counts so scan,
    publish-finalize and the golden vectors agree; legacy keys keep
    their phase (six non-I letters) denominator, final keys use all
    seven letters including the engine-emitted final I."""
    cc = R.can_slim_counts(results)
    return {
        "minervini8of8": sum(1 for r in results
                             if r["minervini"]["status"] == "pass"),
        "canSlimCompletePass": cc["completePass"],
        "canSlimEvaluableCompletePass": cc["evaluableCompletePass"],
        "canSlimEvaluable": cc["phaseEvaluable"],
        "canSlimFinalEvaluable": cc["evaluable"],
        "canSlimIFinal": cc["iFinal"],
        "canSlimLabel": "I 已 enforced（i.public_13f_broadening.v1；Karlos 2026-12-22 directed，promotion gate 未過）；完整通過計入 I",
        "vcpCandidates": pat_counts.get("vcpCandidates"),
        "cupHandleCandidates": pat_counts.get("cupHandleCandidates"),
        "custom": None,
        "customLabel": "自選篩選 n/a（watchlist 存面板 server，引擎無此數）",
    }


def finalize_can_slim_report(report):
    """Recompute report-level CAN SLIM aggregates from final rows.

    Pinning I mutates rows after the scan computed unknownCounts /
    quickScreener / dashboard; without this the published payload
    carried final-I rows under pre-I counts. Call after pinning,
    before publish/write. Returns the report."""
    rows = report.get("results") or []
    cc = R.can_slim_counts(rows)
    report["unknownCounts"] = cc["unknownCounts"]
    counts = report.setdefault("counts", {})
    counts["fullyEvaluated"] = cc["evaluable"]
    counts["phaseEvaluableCompleteCount"] = cc["phaseEvaluable"]
    counts["canSlimCompletePass"] = cc["completePass"]
    report["canSlimFinal"] = cc["iFinal"]
    aligned = [r for r in rows
               if r.get("dataStatus", "aligned") == "aligned"]
    pat_counts = {k: counts.get(k) for k in
                  ("vcpCandidates", "cupHandleCandidates")}
    quick = quick_screener(aligned or rows, pat_counts)
    report["quickScreener"] = quick
    dash = report.get("dashboard")
    if isinstance(dash, dict):
        dash["quickScreener"] = quick
    return report


def _truncate_bars(bars, as_of):
    """Bars up to as_of inclusive; future bars never leak into a
    snapshot labelled as_of. Non-date list fields slice in step."""
    if not bars or not as_of or not bars.get("dates"):
        return bars
    dates = bars["dates"]
    n = 0
    while n < len(dates) and dates[n] <= as_of:
        n += 1
    if n == len(dates):
        return bars
    return {k: (v[:n] if isinstance(v, list) and len(v) == len(dates)
                else v)
            for k, v in bars.items()}


def session_alignment(bars_map, symbols):
    """Align mixed trading dates to one snapshot session.

    as_of = modal last-bar date (ties -> latest date, so a tie
    never labels the newer session stale). Per symbol: aligned
    (last == as_of), stale (last < as_of: price conclusions are
    unknown, never silently evaluated as current), future
    (last > as_of: bars truncated to as_of, then aligned), or
    missing (no bars). Previously only >7-calendar-day lags were
    stale, so a 1-session lag mixed two sessions in RS, movers,
    Minervini/CAN SLIM and pattern states under one asOf label.
    """
    from collections import Counter
    lasts = {}
    for s in symbols:
        b = bars_map.get(s) or {}
        dates = b.get("dates") or []
        lasts[s] = dates[-1] if dates else None
    counter = Counter(d for d in lasts.values() if d)
    if counter:
        top = max(counter.values())
        as_of = max(d for d, c in counter.items() if c == top)
    else:
        as_of = None
    out = {}
    for s in symbols:
        last = lasts[s]
        if last is None or as_of is None:
            status = "missing"
        elif last == as_of:
            status = "aligned"
        elif last < as_of:
            status = "stale"
        else:
            status = "future"
        lag = None
        if last and as_of:
            lag = (_date.fromisoformat(as_of)
                   - _date.fromisoformat(last)).days
        out[s] = {"status": status, "lastBarDate": last,
                  "asOf": as_of, "lagCalendarDays": lag}
    return as_of, out


def dashboard(results, index_bars, as_of, pat_counts, rk=None):
    """總覽 dashboard block: indices + sector heatmap + RS top3 + quick counts."""
    indices = [index_card(k, n, s, (index_bars or {}).get(s), as_of)
               for k, n, s in INDEX_DEFS]
    heat = sector_heatmap(results)
    quick = quick_screener(results, pat_counts)
    rs_top3 = ((rk or rankings(results)).get("top10ByRs") or [])[:3]
    return {"indices": indices, "sectorHeatmap": heat, "rsTop3": rs_top3,
            "quickScreener": quick}


def _scan_error_row(symbol, name, sector, indices, rating, bars_entry,
                    exc, alignment=None):
    """Downstream-safe row for a symbol whose evaluation raised.

    One bad symbol (corrupt bars, detector edge case) must not
    kill the whole 518-name scan. Every rule is unknown -- never
    a fabricated pass/fail -- and the error is carried on the row
    (scanError) so coverage loss is visible, not silent.
    """
    closes = (bars_entry or {}).get("close") or []
    dates = (bars_entry or {}).get("dates") or []
    rules = {k: "unknown" for k in "CANSLIM"}
    return {
        "volumeRatio50": None,
        "sModes": {m: {"status": "unknown"} for m in
                   ("base_high", "pattern", "recent_breakout")},
        "dayChangePct": None, "gapPct": None, "rangePct": None,
        "dollarVolume": None,
        "catalystProxy": {"recent8k": False, "latest": None,
                          "windowDays": 30},
        "symbol": symbol, "name": name, "sector": sector,
        "indices": indices, "spark20": spark20(closes),
        "finvizUrl": finviz_url(symbol),
        "pat": {"pattern": None, "state": "error", "pivot": None,
                "invalidation": None, "dist_pct": None,
                "triggered_at": None, "confirmed_at": None},
        "candle": {"signals": []},
        "chartPat": {"primary": None, "secondary": []},
        "patternScan": {
            "counts_by_timeframe": {tf: {} for tf in PE.TIMEFRAMES},
            "best_active": None},
        "close": closes[-1] if closes else None,
        "lastBarDate": dates[-1] if dates else None,
        "dataStatus": (alignment or {}).get("status", "missing")
        if (alignment or {}).get("status") != "future" else "aligned",
        "sessionAlignment": alignment,
        "rs": rating, "rs_exclusion": None,
        "minervini": {"status": "unknown", "passed_count": 0,
                      "rules": {}},
        "can_slim": {"status": "unknown", "label": "待補證據",
                     "group": "待補證據", "rules": rules,
                     "rule_reasons": {k: "scan_error" for k in rules},
                     "evidence": {}, "iFinal": False},
        "scanError": f"{type(exc).__name__}: {exc}",
    }


def run_scan(limit=None, offline=False, workers=8, chart_dir=None):
    executed_at = datetime.now(timezone.utc)
    evidence_cutoff = executed_at  # frozen at scan start (§16.7)
    snap = D.fetch_universe(offline=offline)
    all_constituents = snap["constituents"]
    constituents = all_constituents[:limit] if limit else all_constituents
    symbols = [c["symbol"] for c in constituents]
    names = {c["symbol"]: c["name"] for c in constituents}
    sectors = {c["symbol"]: c.get("sector") for c in constituents}
    memberships = {c["symbol"]: c.get("indices", ["SPX"]) for c in constituents}
    # Full-universe denominator: a --limit scan is partial and must
    # be labelled as such everywhere a publish/coverage guard reads
    # it (RS publish gate, release publish, panel reseed).
    universe_size = max(len(all_constituents), snap.get("count") or 0)
    is_partial = len(constituents) < universe_size

    bars_map = D.fetch_all_bars(symbols + ["^GSPC"], offline=offline, workers=workers)
    bench = bars_map.pop("^GSPC", None)
    # Session alignment: one asOf session; stale rows are unknown,
    # future rows are truncated to asOf (see session_alignment).
    as_of, alignment = session_alignment(bars_map, symbols)
    if as_of is None and bench and bench.get("dates"):
        as_of = bench["dates"][-1]
        _, alignment = session_alignment(bars_map, symbols)
        for info in alignment.values():
            info["asOf"] = as_of
    effective_bars = {}
    for s in symbols:
        b = bars_map.get(s)
        if b and alignment[s]["status"] == "future":
            b = _truncate_bars(b, as_of)
        if b:
            effective_bars[s] = b
    aligned_bars = {s: effective_bars[s] for s in symbols
                    if alignment[s]["status"] in ("aligned", "future")
                    and s in effective_bars}
    stale = {s for s in symbols
             if alignment[s]["status"] in ("stale", "missing")}
    # Benchmark aligned to the same session: truncated if ahead,
    # unknown (never a stale pass/fail) if it lags asOf.
    bench_eff = _truncate_bars(bench, as_of) if bench else None
    bench_dates = (bench_eff or {}).get("dates") or []
    bench_date = bench_dates[-1] if bench_dates else None
    bench_status = ("aligned" if bench_date == as_of and as_of
                    else "stale" if bench_date else "missing")
    market_ok = (R.market_proxy(bench_eff["close"])
                 if bench_status == "aligned" and bench_eff else None)

    closes_map = {s: b["close"] for s, b in effective_bars.items()}
    liq_map = {s: _liquidity(b) for s, b in effective_bars.items()}
    rs = R.muse_rs(symbols, closes_map, liq_map, stale,
                   universe_size=universe_size)
    ratings = rs["ratings"]

    ticker_cik = D.fetch_ticker_cik(offline=offline)
    eps_map = D.fetch_all_eps(symbols, ticker_cik, offline=offline)
    filings8k_map = D.fetch_all_8k(symbols, ticker_cik, offline=offline)
    # refresh=True on online scans for every non-constituent series too:
    # cache-forever here froze TLT/HYG/IEF at 2026-12-14 while constituents
    # advanced to 12-16, silently killing replica safeHaven (factorGuard
    # FAIL) and leaving index cards stale_vs_asOf.
    vix = D.fetch_bars("^VIX", offline=offline, refresh=not offline)

    results = []
    for s in symbols:
        try:
            b = effective_bars.get(s)
            bars = {"open": b.get("open") or b["close"], "close": b["close"], "high": b["high"], "low": b["low"],
                    "volume": b["volume"]} if b else {"open": [], "close": [], "high": [], "low": [], "volume": []}
            rating = ratings.get(s, {}).get("rating")
            mv = R.minervini(bars, rating)
            c_growth, c_reason, c_ev = eps_growth_c(eps_map.get(s, []), evidence_cutoff)
            a_res, a_reason, a_ev = annual_a(eps_map.get(s, []), evidence_cutoff)
            is_nh = R.new_high(bars)
            cs = R.can_slim(c_eps_growth=c_growth, c_reason=c_reason,
                            a_result=a_res, a_reason=a_reason,
                            is_new_high=is_nh, catalyst=None,
                            s_rule=R.base_high(bars), rs_rating=rating,
                            market_ok=market_ok)
            trend_ok = all(mv["rules"][k]["status"] == "pass" for k in
                           ("price_above_150_200", "price_above_50", "above_52w_low"))
            df = pd.DataFrame(bars)  # built once per symbol, shared read-only
            pat = P.evaluate_pattern(df, trend_ok)
            chart_pat = P.evaluate_chart_patterns(df, trend_ok)
            pattern_scan = PE.compact_pattern_scan(PE.evaluate_timeframes(
                b or {}, trend_ok, daily_chart=chart_pat, daily_pat=pat))
            _lv = P.chart_levels(df)
            _levels = [pat.get("pivot"), pat.get("invalidation")]
            for _cp in ([chart_pat["primary"]] if chart_pat["primary"] else []) + chart_pat["secondary"]:
                _levels += [_cp.get("pivot"), _cp.get("invalidation")]
            for _z in _lv["zones"]:
                _levels += [_z["low"], _z["high"]]
            candle = CD.evaluate_candles(df, key_levels=_levels)
            dates = b["dates"] if b else []
            pat_out = {k: v for k, v in pat.items()
                       if k not in ("triggered_idx", "confirmed_idx")}
            pat_out["triggered_at"] = (dates[pat["triggered_idx"]]
                if pat["triggered_idx"] is not None and pat["triggered_idx"] < len(dates) else None)
            pat_out["confirmed_at"] = (dates[pat["confirmed_idx"]]
                if pat["confirmed_idx"] is not None and pat["confirmed_idx"] < len(dates) else None)
            sm = s_modes(bars, pat, cs["rules"]["S"])
            cat = catalyst_proxy(filings8k_map.get(s, []), as_of)
            align = alignment[s]
            data_status = ("aligned" if align["status"] in
                           ("aligned", "future") else align["status"])
            if data_status != "aligned":
                # Stale/missing session: price-derived conclusions
                # are unknown, labelled stale_session -- never
                # evaluated as if the last bar were the asOf bar.
                # Fundamentals (C/A) and market (M) keep their own
                # evidence; the row close/lastBarDate stay visible.
                reason = f"stale_session:{align['lastBarDate']}!={as_of}"
                mv = {"status": "unknown", "passed_count": 0,
                      "rules": {k: R.rule("unknown", reason=reason)
                                for k in mv["rules"]}}
                cs_rules = {k: v["status"]
                            for k, v in cs["rules"].items()}
                cs_reasons = {k: v["reason"]
                              for k, v in cs["rules"].items()
                              if v["reason"]}
                for k in ("N", "S", "L"):
                    cs_rules[k] = "unknown"
                    cs_reasons[k] = reason
                cs = {**cs, **R.relabel_can_slim(cs_rules),
                      "_rules": cs_rules, "_reasons": cs_reasons}
                sm = {m: {"status": "unknown", "reason": reason}
                      for m in sm}
                pat_out = {**pat_out, "state": "unknown",
                           "status": "unknown",
                           "label": "stale_session",
                           "raw_state": pat_out.get("state")}
                def _stale_pat(x):
                    return ({**x, "status": "unknown",
                             "raw_status": x.get("status")}
                            if x else x)
                chart_pat = {**chart_pat, "status": "unknown",
                             "primary": _stale_pat(
                                 chart_pat.get("primary")),
                             "secondary": [_stale_pat(x) for x in
                                           chart_pat.get(
                                               "secondary", [])]}
                pattern_scan = {
                    "counts_by_timeframe": {
                        tf: {} for tf in PE.TIMEFRAMES},
                    "best_active": None}
            else:
                cs = {**cs,
                      "_rules": {k: v["status"]
                                 for k, v in cs["rules"].items()},
                      "_reasons": {k: v["reason"]
                                   for k, v in cs["rules"].items()
                                   if v["reason"]}}
            results.append({
                "volumeRatio50": volume_ratio50(bars), "sModes": sm, **mover_fields(bars),
                "catalystProxy": cat,
                "symbol": s, "name": names.get(s), "sector": sectors.get(s),
                "indices": memberships.get(s, []),
                "spark20": spark20(bars["close"]),
                "finvizUrl": finviz_url(s), "pat": pat_out,
                "candle": candle, "chartPat": chart_pat,
                "patternScan": pattern_scan,
                "close": bars["close"][-1] if bars["close"] else None,
                "lastBarDate": b["dates"][-1] if b and b["dates"] else None,
                "dataStatus": data_status,
                "sessionAlignment": align,
                "rs": ratings.get(s), "rs_exclusion": rs["exclusions"].get(s),
                "minervini": {"status": mv["status"], "passed_count": mv["passed_count"],
                              "rules": {k: v["status"] for k, v in mv["rules"].items()}},
                "can_slim": {"status": cs["status"], "label": cs["label"], "group": cs["group"],
                             "rules": cs["_rules"],
                             "rule_reasons": cs["_reasons"],
                             "iFinal": False,
                             "evidence": {"C": c_ev, "A": a_ev,
                                          "S": cs["rules"]["S"]["observed"],
                                          "N": {"newHigh": is_nh, "catalystProxy8k": cat},
                                          "I": {"status": "unknown",
                                                "reason": "i.public_13f_broadening.v1 enforced (pinned per release; Karlos-directed 2026-12-22, promotion gate unmet)"}}},
            })

        except Exception as exc:  # per-symbol guard
            log.warning("scan symbol %s failed (%s: %s); "
                        "unknown row emitted", s,
                        type(exc).__name__, exc)
            results.append(_scan_error_row(
                s, names.get(s), sectors.get(s),
                memberships.get(s, []), ratings.get(s),
                effective_bars.get(s), exc,
                alignment=alignment[s]))
    aligned_results = [r for r in results
                       if r.get("dataStatus") == "aligned"]
    _cc = R.can_slim_counts(results)
    fully = _cc["evaluable"]
    phase_complete = _cc["phaseEvaluable"]
    unknown_counts = _cc["unknownCounts"]
    pat_counts = {
        "vcpCandidates": sum(1 for r in aligned_results if r["pat"]["pattern"] == "VCP"
                             and r["pat"]["state"] in ("candidate", "confirmed", "weak_breakout")),
        "cupHandleCandidates": sum(1 for r in aligned_results if r["pat"]["pattern"] == "CUP_HANDLE"
                             and r["pat"]["state"] in ("candidate", "confirmed", "weak_breakout")),
        "breakoutConfirmed": sum(1 for r in aligned_results if r["pat"]["state"] == "confirmed"),
        "breakoutWeak": sum(1 for r in aligned_results if r["pat"]["state"] == "weak_breakout"),
        "patternInsufficientData": sum(1 for r in aligned_results if r["pat"]["state"] == "insufficient_data"),
        "patternSimilarNotUptrend": sum(1 for r in aligned_results if r["pat"]["state"] == "similar_not_uptrend"),
        "patternNoSetup": sum(1 for r in aligned_results if r["pat"]["state"] == "no_setup"),
    }
    candle_counts = {}
    for r in aligned_results:
        for sig in r["candle"]["signals"]:
            k = f"{sig['key']}:{sig['direction']}"
            candle_counts[k] = candle_counts.get(k, 0) + 1
    chart_counts = {}
    for r in aligned_results:
        pats = ([r["chartPat"]["primary"]] if r["chartPat"]["primary"] else []) \
            + r["chartPat"]["secondary"]
        for x in pats:
            k = f"{x['pattern']}:{x['status']}"
            chart_counts[k] = chart_counts.get(k, 0) + 1
    sid = D.snapshot_id({"constituents": snap.get("sources"), "symbols": symbols,
                         "asOf": as_of, "bars": {s: (b["dates"][-1], len(b["dates"]))
                                                 for s, b in bars_map.items()},
                         "rules": R.RULE_VERSIONS})
    _sent_inputs = SENT_FETCH.fetch_sentiment_inputs(offline=offline)
    _cnn = _sent_inputs["cnn"]
    _extras = {t: _truncate_bars(
                   D.fetch_bars(t, offline=offline, refresh=not offline),
                   as_of)
               for t in ("HYG", "IEF", "TLT")}
    vix = _truncate_bars(vix, as_of)
    _replica = SENT_REPLICA.muse_proxy_v4(
        aligned_bars, bench_eff, vix, _extras, _cnn,
        fred=_sent_inputs["fred"])
    _replica["role"] = "fallback/on-request (CNN is primary default)"
    _primary = SENT_REPLICA.select_primary(_cnn, _replica)
    _rk = rankings(aligned_results)
    _index_bars = {"^GSPC": bench, "^VIX": vix}
    for _sym in ("^IXIC", "^DJI", "DX-Y.NYB"):
        _index_bars[_sym] = D.fetch_bars(_sym, offline=offline,
                                         refresh=not offline)
    _dash = dashboard(aligned_results, _index_bars, as_of, pat_counts, rk=_rk)
    report = {
        "asOf": as_of, "executedAt": executed_at.isoformat(),
        "evidenceCutoffAt": evidence_cutoff.isoformat(),
        "seriesSnapshotId": sid, "ruleVersions": {**R.RULE_VERSIONS, "patterns": P.PATTERN_VERSION,
                         "candle": CD.CANDLE_VERSION,
                         "chartPatterns": P.CHART_PATTERN_VERSION,
                         "patternEngine": PE.PATTERN_ENGINE_VERSION},
        "universe": "S&P 500 ∪ NASDAQ-100 ∪ Dow Jones Industrial Average (union, deduped by symbol)",
        "scanScope": {"limit": limit,
                      "scannedCount": len(constituents),
                      "universeCount": universe_size,
                      "isPartial": is_partial},
        "sessionAlignment": {
            "asOf": as_of,
            "aligned": sum(1 for i in alignment.values()
                           if i["status"] == "aligned"),
            "futureTruncated": sum(1 for i in alignment.values()
                                   if i["status"] == "future"),
            "stale": sum(1 for i in alignment.values()
                         if i["status"] == "stale"),
            "missing": sum(1 for i in alignment.values()
                           if i["status"] == "missing"),
            "staleSymbols": sorted(
                s for s, i in alignment.items()
                if i["status"] in ("stale", "missing"))},
        "canSlimFinal": False,
        "universeDetail": {"indexCounts": snap.get("indexCounts"),
                           "unionCount": universe_size,
                           "scannedCount": len(constituents),
                           "isPartial": is_partial,
                           "scanLimit": limit,
                           "overlap": snap.get("overlap"),
                           "newVsSpx": snap.get("newVsSpx"),
                           "sources": snap.get("sources"),
                           "rsMethodologyNote": "方法變更（phase3a）: Muse RS 排名池由 S&P 500 擴大為 "
                           "SPX∪NDX∪DJI union，RS rating 與舊快照不可直接比較；"
                           "每行 indices 標明 SPX/NDX/DJI 成員資格。"},
        "constituentsSnapshot": {"source": "Wikipedia constituent lists (SPX/NDX/DJI)",
                                 "snapshotDate": max((v.get("snapshotDate") or "")
                                                     for v in (snap.get("sources") or {}).values()),
                                 "retrievedAt": max((v.get("retrievedAt") or "")
                                                    for v in (snap.get("sources") or {}).values())},
        "counts": {**rs["counts"], "fullyEvaluated": fully,
                   "phaseEvaluableCompleteCount": phase_complete,
                   "barsFetched": len(bars_map), "staleSeries": len(stale),
                   "alignedSeries": len(aligned_results), **pat_counts},
        "rs": {"status": rs["status"], "coverage_T": rs["coverage_T"],
               "coverage_U": rs["coverage_U"]},
        "marketProxy": {"benchmark": "^GSPC", "closeAboveSma50AboveSma200": market_ok,
                        "benchmarkDate": bench_date,
                        "status": bench_status,
                        "label": "本地代理，非 IBD 市場確認"},
        "unknownCounts": unknown_counts,
        "enrichment": {
            "sectorCoverage": sum(1 for r in results if r["sector"]),
            "spark20Coverage": sum(1 for r in results if len(r["spark20"]) == 20),
            "spark20Partial": sum(1 for r in results if 0 < len(r["spark20"]) < 20),
            "finvizUrlCoverage": sum(1 for r in results if r["finvizUrl"]),
        },
        "sentiment": {"primary": _primary,
                      "cnnFearGreed": _cnn,
                      "replica": _replica,
                      "inputBundle": _sent_inputs["bundle"],
                      "breadth": SENT_REPLICA.breadth(aligned_bars),
                      "museProxy": SENT_REPLICA.muse_proxy_v3(
                          aligned_bars, bench_eff, vix, _extras, _cnn,
                          fred=_sent_inputs["fred"]),
                      "museProxyV2Legacy": SENT_REPLICA.muse_proxy_v2(
                          aligned_bars, bench_eff, vix, _extras, _cnn),
                      "museProxyLegacy": SENT_REPLICA.muse_proxy(
                          bench_eff["close"] if bench_eff else None,
                          SENT_REPLICA.breadth(aligned_bars),
                          vix["close"] if vix else None),
                      "vix": {"close": vix["close"][-1] if vix and vix["close"] else None,
                              "date": vix["dates"][-1] if vix and vix["dates"] else None,
                              "source": "Yahoo ^VIX"}},
        "rankings": _rk, "movers": movers(aligned_results),
        "dashboard": _dash, "indices": _dash["indices"],
        "sectorHeatmap": _dash["sectorHeatmap"],
        "quickScreener": _dash["quickScreener"],
        "sModeCounts": {m: {st: sum(1 for r in results if r["sModes"][m]["status"]==st)
                            for st in ("pass","fail","unknown")}
                        for m in ("base_high","pattern","recent_breakout")},
        "catalystProxyCount": sum(1 for r in results if r["catalystProxy"]["recent8k"]),
        "volumeRatio50Coverage": sum(1 for r in results if r["volumeRatio50"] is not None),
        "candleCounts": candle_counts,
        "candleSignalNames": sum(1 for r in aligned_results if r["candle"]["signals"]),
        "chartPatternCounts": chart_counts,
        "chartPatternPrimary": sum(1 for r in aligned_results if r["chartPat"]["primary"]),
        "patternScanCounts": {
            tf: {k: sum(r["patternScan"]["counts_by_timeframe"][tf].get(k, 0)
                        for r in aligned_results)
                 for k in sorted({k for r in aligned_results for k in
                                  r["patternScan"]["counts_by_timeframe"][tf]})}
            for tf in PE.TIMEFRAMES},
        "patternScanStocksWithBestActive": sum(
            1 for r in aligned_results if r["patternScan"]["best_active"]),
        "patternScanIntraday": {"1H": "unavailable_no_source",
                                "4H": "unavailable_no_source"},
        "results": results,
    }
    report["patternEvents"] = EV.upsert_events(
        aligned_results, aligned_bars, as_of)
    if chart_dir:
        report["charts"] = export_charts(results, effective_bars, chart_dir)
    return report


def export_charts(results, bars_map, chart_dir):
    """Per-ticker chart payloads for ALL rows (rounded, compact)."""
    out = Path(chart_dir); out.mkdir(parents=True, exist_ok=True)
    active = list(results)
    total_bytes = 0
    for r in active:
        b = bars_map.get(r["symbol"])
        if not b:
            continue
        df = pd.DataFrame({"open": b.get("open") or b["close"], "high": b["high"],
                           "low": b["low"], "close": b["close"], "volume": b["volume"]})
        lv = P.chart_levels(df)
        def _r(x): return round(float(x),2) if x is not None else None
        bars120 = [[b["dates"][i], _r(b["open"][i] if b.get("open") else b["close"][i]),
                    _r(b["high"][i]), _r(b["low"][i]), _r(b["close"][i]),
                    int(b["volume"][i]) if b["volume"][i] is not None else None]
                   for i in range(max(0, len(b["dates"]) - 120), len(b["dates"]))]
        payload = {"symbol": r["symbol"], "bars": bars120,
                   # trendline bar indices are in full-series coordinates;
                   # panel reseed rebases by this offset (scripts/panel-reseed.py)
                   "windowStartIdx": max(0, len(b["dates"]) - 120),
                   "atr14": lv["atr14"], "pivot": r["pat"]["pivot"],
                   "invalidation": r["pat"]["invalidation"],
                   "sr_zones": lv["zones"], "trendlines": lv["lines"],
                   "pattern": r["pat"]["pattern"], "state": r["pat"]["state"]}
        text = json.dumps(payload, ensure_ascii=False, separators=(",",":"))
        (out / f"{r['symbol']}.json").write_text(text)
        total_bytes += len(text.encode())
    return {"count": len(active), "bytes": total_bytes, "dir": str(out)}


def render_markdown(rep: dict) -> str:
    res = rep["results"]
    def syms(pred):
        return [r for r in res if pred(r)]
    mv_pass = syms(lambda r: r["minervini"]["status"] == "pass")
    cs_eval_pass = syms(lambda r: r["can_slim"]["label"] == "可評估項全通過；I 待補")
    groups = {g: syms(lambda r, g=g: r["can_slim"]["group"] == g)
              for g in ("完整通過", "待補證據", "不符合")}
    top_rs = sorted([r for r in res if r["rs"]], key=lambda r: -r["rs"]["rating"])[:20]
    c = rep["counts"]
    lines = [
        f"# 掃描報告 — SPX ∪ NDX ∪ DJI（asOf {rep['asOf']}）",
        "",
        f"- seriesSnapshotId: `{rep['seriesSnapshotId']}`｜evidenceCutoffAt: {rep['evidenceCutoffAt']}",
        f"- 成分快照: {rep['constituentsSnapshot']['source']}（{rep['constituentsSnapshot']['snapshotDate']}）",
        f"- 股票池: {rep.get('universe')}；各指數 {(rep.get('universeDetail') or {}).get('indexCounts')}，"
        f"union {(rep.get('universeDetail') or {}).get('unionCount')}，重疊 {(rep.get('universeDetail') or {}).get('overlap')}，"
        f"非 SPX 新增 {(rep.get('universeDetail') or {}).get('newVsSpx')}",
        f"- {(rep.get('universeDetail') or {}).get('rsMethodologyNote')}",
        f"- 市場代理 M: SPX close>SMA50>SMA200 = {rep['marketProxy']['closeAboveSma50AboveSma200']}（本地代理，非 IBD 市場確認）",
        f"- Muse RS: {rep['rs']['status']}，覆蓋 |R|/|T| = {rep['rs']['coverage_T']:.1%}，|R|/|U| = {rep['rs']['coverage_U']:.1%}",
        f"- 掃描範圍: {(rep.get('scanScope') or {}).get('scannedCount')}/{(rep.get('scanScope') or {}).get('universeCount')}"
        f"{'（partial/limited，唔可 publish release）' if (rep.get('scanScope') or {}).get('isPartial') else ''}"
        f"；session alignment: {rep.get('sessionAlignment')}",
        "",
        "## 覆蓋分母",
        "",
        "| universeSize \\|U\\| | rsCoverageDenominator \\|T\\| | rsEligible \\|R\\| | fullyEvaluated | phaseEvaluableCompleteCount | 日線取得 |",
        "|---|---|---|---|---|---|",
        f"| {c['universeSize']} | {c['rsCoverageDenominator']} | {c['rsEligible']} | {c['fullyEvaluated']} | {c['phaseEvaluableCompleteCount']} | {c['barsFetched']} |",
        "",
        f"CAN SLIM 各項 unknown 數: {rep['unknownCounts']}（canSlimFinal={rep.get('canSlimFinal')}；未 pin I 前 status/group 為 provisional）",
        f"Enrichment: sector {rep.get('enrichment', {}).get('sectorCoverage')}/{len(res)}，"
        f"spark20（20 點）{rep.get('enrichment', {}).get('spark20Coverage')}/{len(res)}，"
        f"Finviz 連結 {rep.get('enrichment', {}).get('finvizUrlCoverage')}/{len(res)}（外部連結，無抓取）",
        "",
        "## 分組（CAN SLIM 風格）",
        "",
        f"- 完整通過: {len(groups['完整通過'])}",
        f"- 待補證據: {len(groups['待補證據'])}",
        f"- 不符合: {len(groups['不符合'])}",
        "",
        "### 可評估項全通過；I 待補",
        "",
    ]
    if cs_eval_pass:
        lines += ["| Symbol | Name | Close | Muse RS | C | A | N | S | L | M |", "|---|---|---|---|---|---|---|---|---|---|"]
        for r in cs_eval_pass:
            q = r["can_slim"]["rules"]
            lines.append(f"| {r['symbol']} | {r['name']} | {r['close']} | {r['rs']['rating'] if r['rs'] else '—'} "
                         f"| {q['C']} | {q['A']} | {q['N']} | {q['S']} | {q['L']} | {q['M']} |")
    else:
        lines.append("（無）")
    lines += ["", f"## Minervini 八項全通過（{len(mv_pass)} 檔，以 Muse RS 計算）", ""]
    if mv_pass:
        lines += ["| Symbol | Name | Close | Muse RS |", "|---|---|---|---|"]
        for r in mv_pass:
            lines.append(f"| {r['symbol']} | {r['name']} | {r['close']} | {r['rs']['rating'] if r['rs'] else '—'} |")
    else:
        lines.append("（無）")
    lines += ["", "## Muse RS 前 20（池內排名，非官方 IBD 評級）", "",
              "| Symbol | Name | Rating | Percentile | Raw |", "|---|---|---|---|---|"]
    for r in top_rs:
        lines.append(f"| {r['symbol']} | {r['name']} | {r['rs']['rating']} | {r['rs']['percentile']:.1f} | {r['rs']['raw']:.3f} |")
    pat_active = [r for r in res if r["pat"]["state"] in
                  ("candidate", "confirmed", "weak_breakout", "extended",
                   "similar_not_uptrend")]
    pat_active.sort(key=lambda r: (-(r["rs"]["rating"] if r["rs"] else 0),
                                   abs(r["pat"]["dist_pct"] or 999)))
    lines += ["", "## Phase 2 形態（VCP／杯柄，muse.patterns.v1）", "",
              f"- VCP 候選 {c.get('vcpCandidates')}｜杯柄候選 {c.get('cupHandleCandidates')}"
              f"｜突破確認 {c.get('breakoutConfirmed')}｜弱突破 {c.get('breakoutWeak')}"
              f"｜結構相似未處上升趨勢 {c.get('patternSimilarNotUptrend')}"
              f"｜無形態 {c.get('patternNoSetup')}｜資料不足 {c.get('patternInsufficientData')}", ""]
    if pat_active:
        lines += ["| Symbol | Pattern | State | Muse RS | 距樞紐% | Pivot | 失效價 | ATR14 |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in pat_active[:40]:
            q = r["pat"]
            lines.append(f"| {r['symbol']} | {q['pattern']} | {q['state']} | "
                         f"{r['rs']['rating'] if r['rs'] else '—'} | {q['dist_pct']} | "
                         f"{q['pivot']} | {q['invalidation']} | {q['atr14']} |")
    else:
        lines.append("（無活躍形態）")
    if rep.get("charts"):
        lines += ["", f"圖表 payload: {rep['charts']['count']} 檔，"
                  f"{rep['charts']['bytes']/1024:.0f} KB，{rep['charts']['dir']}"]
    lines += ["", f"## K線形態（近3日，{CD.CANDLE_VERSION}）", "",
              f"- 有訊號 {rep.get('candleSignalNames')} 檔；分佈: {rep.get('candleCounts')}", ""]
    candle_rows = [r for r in res if r["candle"]["signals"]]
    candle_rows.sort(key=lambda r: -max(s["strength"] for s in r["candle"]["signals"]))
    if candle_rows:
        lines += ["| Symbol | 訊號 | 方向 | 幾日前 | 強度 | 量確認 | Muse RS |",
                  "|---|---|---|---|---|---|---|"]
        for r in candle_rows[:40]:
            for s in r["candle"]["signals"]:
                lines.append(f"| {r['symbol']} | {s['name_zh']} | {s['direction']} | "
                             f"{s['bars_ago']} | {s['strength']} | {s['volume_confirm']} | "
                             f"{r['rs']['rating'] if r['rs'] else '—'} |")
    lines += ["", f"## 圖表形態（{P.CHART_PATTERN_VERSION}）", "",
              f"- 有主要形態 {rep.get('chartPatternPrimary')} 檔；分佈: {rep.get('chartPatternCounts')}", ""]
    chart_rows = [r for r in res if r["chartPat"]["primary"]
                  and r["chartPat"]["primary"]["status"] in
                  ("candidate", "confirmed", "similar_not_uptrend")]
    chart_rows.sort(key=lambda r: abs(r["chartPat"]["primary"]["dist_pct"] or 999))
    if chart_rows:
        lines += ["| Symbol | 形態 | 方向 | 狀態 | 距觸發% | 頸線/樞紐 | 失效價 | 量度目標 | Muse RS |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in chart_rows[:40]:
            q = r["chartPat"]["primary"]
            lines.append(f"| {r['symbol']} | {q['name_zh']} | {q['direction']} | {q['status']} | "
                         f"{q['dist_pct']} | {q['neckline']} | {q['invalidation']} | {q['target']} | "
                         f"{r['rs']['rating'] if r['rs'] else '—'} |")
    lines += ["", f"## 多週期形態 + RR（{PE.PATTERN_ENGINE_VERSION}，描述性，非建議）", "",
              f"- 有 best/active RR {rep.get('patternScanStocksWithBestActive')} 檔；"
              f"1H/4H unavailable（無盤中源，不抓取）；quality = 幾何吻合度，非勝率", "",
              f"- daily: {((rep.get('patternScanCounts') or {}).get('daily'))}", "",
              f"- weekly: {((rep.get('patternScanCounts') or {}).get('weekly'))}", "",
              f"- monthly: {((rep.get('patternScanCounts') or {}).get('monthly'))}", ""]
    sent=rep.get("sentiment") or {}; cnn=sent.get("cnnFearGreed") or {}
    prim=sent.get("primary") or {}; repl=sent.get("replica") or {}
    br=sent.get("breadth") or {}; proxy=sent.get("museProxy") or {}
    lines += ["", "## 市場情緒與廣度", "",
      f"- 主讀數 primary: {prim.get('source')} {prim.get('score')}（{prim.get('rating')}）— {prim.get('reason')} cnnUnavailable={prim.get('cnnUnavailable')}",
      f"- CNN Fear & Greed（primary default）: {cnn.get('score')}（{cnn.get('rating')}）@{cnn.get('timestamp')}，來源 {cnn.get('source')}",
      f"- Replica v4（fallback/on-request，logistic slope=1）: {repl.get('score')}（{repl.get('rating')}）@{repl.get('asOf')} factorGuard={repl.get('factorGuard')} validation90d={repl.get('validation90d')}",
      f"- 情緒輸入 bundle: {sent.get('inputBundle')}",
      f"- Muse 情緒代理 v3（鏡像 CNN 方法，非官方）: {proxy.get('score')}（{proxy.get('rating')}）@{proxy.get('asOf')} 分項 {proxy.get('componentsAvailable')}/7 junk={proxy.get('junkBondSource')} validation90d={proxy.get('validation90d')}",
      f"- v2 legacy（z-score）: {(sent.get('museProxyV2Legacy') or {}).get('score')} validation90d={(sent.get('museProxyV2Legacy') or {}).get('validation90d')}",
      f"- 舊四項代理 legacy: {(sent.get('museProxyLegacy') or {}).get('score')}",
      f"- VIX: {(sent.get('vix') or {}).get('close')} @{(sent.get('vix') or {}).get('date')}",
      f"- 廣度: >SMA50 {br.get('pctAboveSma50')}%（{br.get('aboveSma50')}/{br.get('sma50Denominator')}），"
      f">SMA200 {br.get('pctAboveSma200')}%，升/跌 {br.get('advancers')}/{br.get('decliners')}，"
      f"52週新高/新低 {br.get('new52wHighs')}/{br.get('new52wLows')}",
      f"- S modes pass/fail/unknown: {rep.get('sModeCounts')}",
      f"- 8-K 催化代理（30日內申報，非催化證明，唔單獨判 N pass）: {rep.get('catalystProxyCount')} 檔",
      f"- volumeRatio50 覆蓋: {rep.get('volumeRatio50Coverage')}/{len(res)}",
      f"- 形態事件持久化: {rep.get('patternEvents')}", ""]
    if proxy.get("components"):
        lines += ["", "| 分項 | 我哋 raw | 我哋分 | CNN 分 | 差距 | raw corr vs CNN raw |",
                  "|---|---|---|---|---|---|"]
        for k,c in proxy["components"].items():
            lines.append(f"| {c['label']}({k}) | {c['raw']} | {c['score']} | "
                         f"{c['cnnScore']} | {c['gapVsCnn']} | {c['rawCorrVsCnnRaw']} (n={c['rawCorrN']}) |")
        lines += ["", f"> {proxy.get('caveat')}；公式 {proxy.get('formula')}"]
    rk=rep.get("rankings") or {}
    lines += ["## 十大排行", "", "### RS 前十", "",
      ", ".join(f"{x['symbol']}({x['rs']})" for x in rk.get("top10ByRs",[])), "",
      "### Minervini 全通過＋最接近樞紐", "",
      ", ".join(f"{x['symbol']}({x.get('distToPivotPct')}%)" for x in rk.get("top10MinerviniNearestPivot",[])), "",
      "### 量比前十", "",
      ", ".join(f"{x['symbol']}({x['volumeRatio50']}x)" for x in rk.get("top10VolumeRatio",[])), "",
      "### 行業強度（median Muse RS）", "",
      "| Sector | Count | Median RS | Minervini pass |", "|---|---|---|---|"]
    for x in rk.get("sectorStrength",[]):
        lines.append(f"| {x['sector']} | {x['count']} | {x['medianRs']} | {x['minerviniPass']} |")

    dash=rep.get("dashboard") or {}
    if dash:
        q=dash.get("quickScreener") or {}
        lines += ["", "## 大市概覽（指數，align asOf）", "",
          "| Index | Symbol | Date | Close | 日變 | 日變% |", "|---|---|---|---|---|---|"]
        for x in dash.get("indices",[]):
            lines.append(f"| {x['name']} | {x['symbol']} | {x['date']} | {x['close']} | "
                         f"{x['dayChange']} | {x['dayChangePct']} |")
        lines += ["", "## 快速篩選", "",
          f"- Minervini 8/8: {q.get('minervini8of8')}｜CAN SLIM {q.get('canSlimLabel')}: "
          f"可評估項全通過 {q.get('canSlimEvaluableCompletePass')}，可評估（六項有結論）{q.get('canSlimEvaluable')}"
          f"｜VCP 候選 {q.get('vcpCandidates')}｜杯柄候選 {q.get('cupHandleCandidates')}"
          f"｜{q.get('customLabel')}", "",
          "## 行業熱力圖（median 日變%）", "",
          "| Sector | Count | Median 日變% | Median RS | 升/跌 |", "|---|---|---|---|---|"]
        for x in dash.get("sectorHeatmap",[]):
            lines.append(f"| {x['sector']} | {x['count']} | {x['medianDayChangePct']} | "
                         f"{x['medianRs']} | {x['advancers']}/{x['decliners']} |")
        lines += ["", "### RS 首三", "",
          ", ".join(f"{x['symbol']}({x['rs']})" for x in dash.get("rsTop3",[])), ""]
    mv=rep.get("movers") or {}
    if mv:
        def _fmt(key, field, suffix="%"):
            return ", ".join(f"{x['symbol']}({x[field]}{suffix})" for x in mv.get(key,[]))
        lines += ["", "## 異動股", "",
          f"- 覆蓋: {mv.get('coverage')}", "",
          "### 升幅前十", "", _fmt("topGainers","dayChangePct"), "",
          "### 跌幅前十", "", _fmt("topLosers","dayChangePct"), "",
          "### 量比異動", "", _fmt("volumeSurge","volumeRatio50","x"), "",
          "### 高開前十", "", _fmt("gapUp","gapPct"), "",
          "### 低開前十", "", _fmt("gapDown","gapPct"), "",
          "### 接近樞紐異動（|距樞紐|≤3%，按日變幅）", "",
          ", ".join(f"{x['symbol']}(日{x['dayChangePct']}%,距樞紐{x['distToPivotPct']}%)"
                    for x in mv.get("nearPivotMovers",[])), ""]
    lines += ["", "> Phase 1 限制：I 無機構來源（unknown）；C/A 為 GAAP diluted EPS，非調整後 EPS；",
              "> 成分快照為擷取日版本，非 point-in-time 歷史成分；S 為 50 日收市新高代理，非形態突破。"]
    return "\n".join(lines) + "\n"
