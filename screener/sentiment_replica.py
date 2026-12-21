"""Sentiment REPLICA layer: own 7-component Fear & Greed computation.
Fallback / on-request only — CNN (sentiment_fetch) is primary default.
v4 = v3 raws + logistic slope=1.0 transform; v2/v3 retained legacy.
鏡像 CNN 方法，非 CNN 官方；換算公式未公開，唔會完全吻合。"""
from __future__ import annotations
import json, math, statistics
from collections import deque
from . import data as D  # noqa: F401  (kept for parity/future use)

def _sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def breadth(bars_map):
    """Pool breadth from cached bars. Counts + denominators, no fabrication."""
    above50 = above200 = adv = dec = unchanged = nh = nl = n50 = n200 = nad = n52 = 0
    for b in bars_map.values():
        c, h, l = b.get("close") or [], b.get("high") or [], b.get("low") or []
        if len(c) >= 50 and c[-1] is not None:
            n50 += 1; above50 += c[-1] > _sma(c, 50)
        if len(c) >= 200 and c[-1] is not None:
            n200 += 1; above200 += c[-1] > _sma(c, 200)
        if len(c) >= 2 and c[-1] is not None and c[-2] is not None:
            nad += 1
            adv += c[-1] > c[-2]; dec += c[-1] < c[-2]; unchanged += c[-1] == c[-2]
        if len(c) >= 253 and len(h) >= 253 and len(l) >= 253:
            n52 += 1
            nh += c[-1] > max(x for x in h[-253:-1] if x is not None)
            nl += c[-1] < min(x for x in l[-253:-1] if x is not None)
    pct = lambda a, n: round(100 * a / n, 2) if n else None
    return {"poolSize": len(bars_map),
            "pctAboveSma50": pct(above50, n50), "aboveSma50": above50, "sma50Denominator": n50,
            "pctAboveSma200": pct(above200, n200), "aboveSma200": above200, "sma200Denominator": n200,
            "advancers": adv, "decliners": dec, "unchanged": unchanged,
            "advanceDeclineRatio": round(adv / dec, 3) if dec else None,
            "new52wHighs": nh, "new52wLows": nl, "highLowDenominator": n52,
            "netNewHighs": nh - nl}


def muse_proxy(bench_closes, br, vix_closes=None):
    """Transparent 0-100 proxy: breadth50 30%, breadth200 20%, SPX vs SMA125
    scaled 25%, VIX inverse scaled 25% (redistributed if VIX missing).
    Labelled Muse 情緒代理， NOT CNN."""
    comps = {}
    if br.get("pctAboveSma50") is not None: comps["breadthSma50"] = br["pctAboveSma50"]
    if br.get("pctAboveSma200") is not None: comps["breadthSma200"] = br["pctAboveSma200"]
    if bench_closes and len(bench_closes) >= 125:
        dev = (bench_closes[-1] / _sma(bench_closes, 125) - 1) * 100
        comps["spxVsSma125"] = round(max(0, min(100, 50 + dev * 5)), 2)
    if vix_closes:
        v = vix_closes[-1]
        comps["vixInverse"] = round(max(0, min(100, (40 - v) / 25 * 100)), 2)
    weights = {"breadthSma50": .30, "breadthSma200": .20, "spxVsSma125": .25, "vixInverse": .25}
    avail = {k: weights[k] for k in comps}
    if not avail:
        return {"label": "Muse 情緒代理（非 CNN）", "isCnn": False, "score": None, "components": comps}
    score = sum(comps[k] * avail[k] for k in comps) / sum(avail.values())
    rating = ("extreme fear" if score < 25 else "fear" if score < 45 else
              "neutral" if score < 55 else "greed" if score < 75 else "extreme greed")
    return {"label": "Muse 情緒代理（非 CNN）", "isCnn": False,
            "score": round(score, 2), "rating": rating, "components": comps,
            "formula": "0.30*breadthSMA50+0.20*breadthSMA200+0.25*clip(50+5*SPXdev125%)+0.25*clip((40-VIX)/25*100), renormalised if missing"}


# ---------------------------------------------------------- proxy v2 (mirror)
SENTIMENT_VERSION = "muse.sentiment.v2"
_Z_K = 20.0          # score = clip(50 + K*z, 0, 100); K calibrated on 90d
_Z_WIN = 252         # trailing window for raw mean/sd
_Z_MIN = 60

# key -> (cnn key, direction, zh label, raw definition)
_COMPONENTS = {
    "momentum": ("market_momentum_sp125", 1, "市場動量",
                 "SPX close vs SMA125 deviation %"),
    "strength": ("stock_price_strength", 1, "股價強度",
                  "pool net 52w highs-lows % of pool"),
    "breadth": ("stock_price_breadth", 1, "股價廣度",
                "McClellan-style volume oscillator EMA19-EMA39 of "
                "(advVol-decVol)/totalVol*100, pool"),
    "putCall": ("put_call_options", -1, "Put/Call",
                "put/call ratio raw series from CNN payload (CBOE/Yahoo/"
                "Stooq free sources unavailable: 403/no symbol, checked "
                "2026-12-16); transform is ours"),
    "vix": ("market_volatility_vix_50", -1, "市場波動",
            "VIX vs its SMA50 deviation %"),
    "junkBond": ("junk_bond_demand", 1, "垃圾債需求",
                 "HYG vs IEF 20d relative return % (spread proxy)"),
    "safeHaven": ("safe_haven_demand", 1, "避險需求",
                  "SPX 20d return minus TLT 20d return %"),
}


def _aligned(bars, dates):
    if not bars:
        return [None] * len(dates)
    m = dict(zip(bars.get("dates") or [], bars.get("close") or []))
    return [m.get(d) for d in dates]


def _rolling_extreme(vals, win, want_max):
    """extreme of vals[j-win:j] per j (prior win bars), O(n) deque."""
    out = [None] * len(vals)
    dq = deque()
    for j, x in enumerate(vals):
        # window for future index j+1..j+win includes x; evict old
        while dq and dq[0] < j - win:
            dq.popleft()
        if j >= win and dq:
            out[j] = vals[dq[0]]
        if x is not None:
            while dq and ((vals[dq[-1]] <= x) if want_max
                          else (vals[dq[-1]] >= x)):
                dq.pop()
            dq.append(j)
    return out


def _raw_series(bars_map, bench, vix, extras, cnn, fred=None):
    """date-aligned raw indicator series on benchmark dates."""
    dates = (bench or {}).get("dates") or []
    n = len(dates)
    spx = _aligned(bench, dates)
    vx = _aligned(vix, dates)
    hy = _aligned((extras or {}).get("HYG"), dates)
    ie = _aligned((extras or {}).get("IEF"), dates)
    tl = _aligned((extras or {}).get("TLT"), dates)
    mom = [None] * n; vixd = [None] * n; junk = [None] * n; safe = [None] * n
    for i in range(n):
        if i >= 124 and spx[i] is not None:
            w = spx[i - 124:i + 1]
            if None not in w:
                mom[i] = (spx[i] / (sum(w) / 125) - 1) * 100
        if i >= 49 and vx[i] is not None:
            w = vx[i - 49:i + 1]
            if None not in w:
                vixd[i] = (vx[i] / (sum(w) / 50) - 1) * 100
        # junk (HYG/IEF) and safe haven (SPX/TLT) are independent feeds:
        # a stale/missing ETF cache must not kill the other component
        # (2026-12-16: TLT/HYG/IEF cache ended 12-14, bench 12-15, and the
        # coupled condition silently dropped safeHaven at replica asOf).
        if i >= 20 and None not in (hy[i], ie[i], hy[i - 20], ie[i - 20]):
            junk[i] = ((hy[i] / hy[i - 20]) / (ie[i] / ie[i - 20]) - 1) * 100
        if i >= 20 and None not in (spx[i], spx[i - 20], tl[i], tl[i - 20]):
            safe[i] = ((spx[i] / spx[i - 20] - 1)
                       - (tl[i] / tl[i - 20] - 1)) * 100
    pos = {d: i for i, d in enumerate(dates)}
    nh = [0] * n; nl = [0] * n; denom = [0] * n
    advv = [0.0] * n; decv = [0.0] * n; totv = [0.0] * n
    for b in (bars_map or {}).values():
        c = b.get("close") or []; h = b.get("high") or []
        lo = b.get("low") or []; v = b.get("volume") or []
        prior_hi = _rolling_extreme(h, 252, True)
        prior_lo = _rolling_extreme(lo, 252, False)
        for j, d in enumerate(b.get("dates") or []):
            gi = pos.get(d)
            if gi is None or j >= len(c):
                continue
            if j >= 1 and c[j] is not None and c[j - 1] is not None \
                    and j < len(v) and v[j]:
                totv[gi] += v[j]
                if c[j] > c[j - 1]:
                    advv[gi] += v[j]
                elif c[j] < c[j - 1]:
                    decv[gi] += v[j]
            if prior_hi[j] is not None and prior_lo[j] is not None \
                    and c[j] is not None:
                denom[gi] += 1
                nh[gi] += c[j] > prior_hi[j]
                nl[gi] += c[j] < prior_lo[j]
    strength = [(nh[i] - nl[i]) / denom[i] * 100 if denom[i] > 100 else None
                for i in range(n)]
    ratio = [(advv[i] - decv[i]) / totv[i] * 100 if totv[i] else None
             for i in range(n)]
    # v3: RANA*1000 on advancing/declining volume only (unchanged excluded)
    rana = [((advv[i] - decv[i]) / (advv[i] + decv[i]) * 1000
             if advv[i] + decv[i] > 0 else None) for i in range(n)]

    def ema(vals, k):
        a = 2 / (k + 1); out = [None] * len(vals); e = None
        for i, x in enumerate(vals):
            if x is None:
                continue
            e = x if e is None else a * x + (1 - a) * e
            out[i] = e
        return out
    e19, e39 = ema(ratio, 19), ema(ratio, 39)
    breadth_s = [(e19[i] - e39[i]) if e19[i] is not None
                 and e39[i] is not None else None for i in range(n)]
    # McClellan Volume Summation Index: cumsum of (EMA19-EMA39 of RANA*1000)
    r19, r39 = ema(rana, 19), ema(rana, 39)
    breadth_sum = [None] * n; running = 0.0
    for i in range(n):
        if r19[i] is not None and r39[i] is not None:
            running += r19[i] - r39[i]
            breadth_sum[i] = running
    # v3 junk: FRED HY-IG OAS spread, latest point on/before each date
    # (forward-fill only, no lookahead); None series if FRED unavailable.
    junk_spread = [None] * n
    fred_points = (fred or {}).get("points") or []
    if fred_points:
        pts = sorted(fred_points, key=lambda p: p["date"])
        j = 0; last_spread = None
        for i, d in enumerate(dates):
            while j < len(pts) and pts[j]["date"] <= d:
                last_spread = pts[j]["spread"]; j += 1
            junk_spread[i] = last_spread
    pc_hist = ((cnn or {}).get("components") or {}).get(
        "put_call_options", {}).get("history") or []
    pc_map = {p["date"]: p["raw"] for p in pc_hist}
    putcall = [pc_map.get(d) for d in dates]
    return dates, {"momentum": mom, "strength": strength,
                   "breadth": breadth_s, "breadthSummation": breadth_sum,
                   "putCall": putcall, "vix": vixd,
                   "junkBond": junk, "junkSpread": junk_spread,
                   "safeHaven": safe}


def _z_score(vals, i, direction):
    if vals[i] is None:
        return None
    w = [x for x in vals[max(0, i - _Z_WIN + 1):i + 1] if x is not None]
    if len(w) < _Z_MIN:
        return None
    sd = statistics.pstdev(w)
    if sd == 0:
        return 50.0
    z = direction * (vals[i] - statistics.mean(w)) / sd
    return max(0.0, min(100.0, 50 + _Z_K * z))


_PCT_WIN = 252
_PCT_MIN = 60


def _pct_rank(vals, i, direction):
    """Rolling 252d percentile rank, mid-rank ties, min 60 obs.

    score = 100*(#below + 0.5*#equal)/n over trailing window incl. current;
    direction=-1 inverts (put/call, VIX dev, junk spread: high raw = fear).
    """
    if vals[i] is None:
        return None
    w = [x for x in vals[max(0, i - _PCT_WIN + 1):i + 1] if x is not None]
    if len(w) < _PCT_MIN:
        return None
    cur = vals[i]
    below = sum(1 for x in w if x < cur)
    equal = sum(1 for x in w if x == cur)
    pct = 100.0 * (below + 0.5 * equal) / len(w)
    return pct if direction >= 0 else 100.0 - pct


SENTIMENT_VERSION_V4 = "muse.sentiment.v4"
_LOGISTIC_SLOPE = 1.0  # balanced point; 0.8/1.2 each win one window (eval 2026-12-16), do not tune


def _logistic_score(vals, i, direction):
    """100/(1+exp(-slope*z)), z trailing-252d (mean/pstdev, min 60 obs).

    Avoids percentile saturation at extremes (v3 four components ~0)
    and clip(50+20z) warm bias (v2). Slope fixed 1.0, not fitted."""
    if vals[i] is None:
        return None
    w = [x for x in vals[max(0, i - _Z_WIN + 1):i + 1] if x is not None]
    if len(w) < _Z_MIN:
        return None
    sd = statistics.pstdev(w)
    if sd == 0:
        return 50.0
    z = direction * (vals[i] - statistics.mean(w)) / sd
    z = max(-60.0, min(60.0, _LOGISTIC_SLOPE * z))
    return 100.0 / (1.0 + math.exp(-z))


def _corr(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    den = math.sqrt(sum((x - mx) ** 2 for x in xs)
                    * sum((y - my) ** 2 for y in ys))
    if den == 0:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den, 3)


SENTIMENT_VERSION_V3 = "muse.sentiment.v3"
_MIN_COMPONENTS_V3 = 5

# v3 raw-series key + definition overrides (direction may flip for junk)
_V3_RAW = {
    "breadth": ("breadthSummation",
                "McClellan Volume Summation Index: cumsum(EMA19-EMA39 of "
                "RANA*1000), RANA=(advVol-decVol)/(advVol+decVol), pool"),
    "junkBondSpread": ("junkSpread",
                "FRED HY-IG OAS spread BAMLH0A0HYM2-BAMLC0A0CM (pp), "
                "latest on/before date; inverted percentile"),
    "junkBondFallback": ("junkBond",
                "HYG vs IEF 20d relative return % (FALLBACK: FRED fetch "
                "failed/unavailable, labelled; not a spread)"),
}


def _mirror_proxy(bars_map, bench, vix, extras, cnn, fred, version):
    """7-component equal-weight mirror of CNN methodology.

    v2 (legacy): raw -> trailing-252d z -> clip(50+20z), all 7 required.
    v3: raw -> rolling 252d percentile rank (mid-rank ties, min 60 obs),
    inverted for put/call, VIX dev, junk spread; breadth = McClellan
    Volume Summation; junk = FRED HY-IG OAS spread (HYG/IEF fallback
    labelled); publish only with >=5 components.
    鏡像 CNN 方法，非 CNN 官方；換算公式未公開，唔會完全吻合。
    """
    is_v3 = version >= 3
    ver = (SENTIMENT_VERSION_V4 if version == 4 else
           SENTIMENT_VERSION_V3 if is_v3 else SENTIMENT_VERSION)
    label = (f"Muse 情緒代理 v{version}（鏡像 CNN 方法，非 CNN 官方）")
    dates, raw = _raw_series(bars_map, bench, vix, extras, cnn, fred=fred)
    if not dates:
        return {"label": label, "version": ver, "isCnn": False,
                "score": None, "components": {}}
    # resolve per-component raw series / direction / definition
    junk_is_spread = is_v3 and any(x is not None
                                   for x in raw["junkSpread"])
    spec = {}
    for key, (cnn_key, direction, zh, definition) in _COMPONENTS.items():
        raw_key, defn, dirn = key, definition, direction
        if is_v3 and key == "breadth":
            raw_key, defn = _V3_RAW["breadth"]
        elif is_v3 and key == "junkBond":
            if junk_is_spread:
                raw_key, defn = _V3_RAW["junkBondSpread"]; dirn = -1
            else:
                raw_key, defn = _V3_RAW["junkBondFallback"]; dirn = 1
        spec[key] = (cnn_key, dirn, zh, defn, raw[raw_key])
    transform = (_logistic_score if version == 4 else
                 _pct_rank if is_v3 else _z_score)
    min_comp = _MIN_COMPONENTS_V3 if is_v3 else len(spec)
    cnn_comps = (cnn or {}).get("components") or {}
    comp_hist = {}
    for i, d in enumerate(dates):
        sc = [transform(spec[k][4], i, spec[k][1]) for k in spec]
        avail = [x for x in sc if x is not None]
        if len(avail) >= min_comp:
            comp_hist[d] = sum(avail) / len(avail)
    last = max(comp_hist) if comp_hist else dates[-1]
    li = dates.index(last)

    def _hist(k):
        return {p["date"]: p["raw"] for p in
                (cnn_comps.get(k) or {}).get("history") or []}

    components = {}
    for key, (cnn_key, direction, zh, definition, series) in spec.items():
        score = transform(series, li, direction)
        cnn_c = cnn_comps.get(cnn_key) or {}
        cnn_raw = _hist(cnn_key)
        # CNN raw momentum/vix = MA level, junk = spread: align definitions.
        if key == "momentum":
            lvl = _hist("market_momentum_sp500")
            cnn_raw = {d: (lvl[d] / v - 1) * 100 for d, v in cnn_raw.items()
                       if d in lvl and v}
        elif key == "vix":
            lvl = _hist("market_volatility_vix")
            cnn_raw = {d: (lvl[d] / v - 1) * 100 for d, v in cnn_raw.items()
                       if d in lvl and v}
        elif key == "junkBond" and not junk_is_spread:
            cnn_raw = {d: -v for d, v in cnn_raw.items()}
        pairs = [(series[i], cnn_raw[d]) for i, d in enumerate(dates)
                 if series[i] is not None and d in cnn_raw]
        components[key] = {
            "label": zh, "definition": definition,
            "raw": round(series[li], 4) if series[li] is not None else None,
            "score": round(score, 2) if score is not None else None,
            "cnnScore": cnn_c.get("score"),
            "gapVsCnn": (round(score - cnn_c["score"], 2)
                         if score is not None
                         and cnn_c.get("score") is not None else None),
            "rawCorrVsCnnRaw": _corr([p[0] for p in pairs],
                                     [p[1] for p in pairs]),
            "rawCorrN": len(pairs),
        }
    scores = [c["score"] for c in components.values()
              if c["score"] is not None]
    score = (round(sum(scores) / len(scores), 2)
             if len(scores) >= min_comp else None)
    rating = (None if score is None else
              "extreme fear" if score < 25 else "fear" if score < 45 else
              "neutral" if score < 55 else "greed" if score < 75
              else "extreme greed")
    cnn_hist = {p["date"]: p["score"]
                for p in (cnn or {}).get("historyAll")
                or (cnn or {}).get("history90") or []}
    pairs = [(comp_hist[d], cnn_hist[d]) for d in sorted(comp_hist)
             if d in cnn_hist][-90:]
    validation = {"n": len(pairs),
                  "corr": _corr([p[0] for p in pairs], [p[1] for p in pairs]),
                  "mae": (round(sum(abs(a - b) for a, b in pairs)
                                / len(pairs), 2) if pairs else None),
                  "bias": (round(statistics.mean([a for a, _ in pairs])
                                 - statistics.mean([b for _, b in pairs]), 2)
                           if pairs else None),
                  "note": ("logistic slope=1.0 transform (fixed, not fitted); "
                           "90d comparison descriptive" if version == 4 else
                           "percentile transform, no calibrated K; "
                           "90d comparison is descriptive" if is_v3 else
                           "in-sample: K calibrated on same 90d window")}
    out = {"label": label, "version": ver, "isCnn": False,
           "score": score, "rating": rating, "asOf": last,
           "componentsAvailable": len(scores),
           "components": components, "validation90d": validation,
           "formula": ("equal-weight mean of 7 components (>=5 to publish); "
                       "each 100/(1+exp(-z_trailing252d(raw))), slope=1.0 "
                       "fixed, direction-adjusted" if version == 4 else
                       "equal-weight mean of 7 components (>=5 to publish); "
                       "each rolling-252d percentile rank (mid-rank ties, "
                       "min 60 obs), inverted for put/call, VIX dev, "
                       "junk spread" if is_v3 else
                       "equal-weight mean of 7 components; each "
                       "clip(50+20*z_trailing252d(raw)), direction-adjusted"),
           "caveat": "鏡像 CNN 方法，非 CNN 官方，換算公式未公開所以唔會完全吻合；"
                     "put/call 原始比率取自 CNN payload（免費主源不可得）"}
    dead = [k for k, c in components.items() if c["score"] is None]
    out["factorGuard"] = {
        "deadFactors": dead,
        "status": "FAIL" if dead else "ok",
        "note": ("silent-factor guard: component(s) with no valid score "
                 "at asOf — investigate feed/definition" if dead else
                 "all 7 components valid at asOf")}
    if is_v3:
        out["junkBondSource"] = ("FRED HY-IG OAS spread" if junk_is_spread
                                 else "HYG/IEF fallback (FRED unavailable)")
        if fred and fred.get("staleCacheError"):
            out["fredStaleCacheError"] = fred["staleCacheError"]
    return out


def muse_proxy_v2(bars_map, bench, vix=None, extras=None, cnn=None):
    """Legacy v2 mirror (z-score transform), retained for comparison."""
    return _mirror_proxy(bars_map, bench, vix, extras, cnn, None, 2)


def muse_proxy_v3(bars_map, bench, vix=None, extras=None, cnn=None,
                  fred=None):
    """v3 mirror: percentile ranks, McClellan summation, FRED junk spread."""
    return _mirror_proxy(bars_map, bench, vix, extras, cnn, fred, 3)


def muse_proxy_v4(bars_map, bench, vix=None, extras=None, cnn=None,
                  fred=None):
    """v4 replica (fallback/on-request): v3 raws + logistic slope=1.0."""
    return _mirror_proxy(bars_map, bench, vix, extras, cnn, fred, 4)


def select_primary(cnn, replica):
    """CNN primary default; replica only when CNN unavailable/stale.

    Returns primary dict {source, score, rating, reason, cnnUnavailable}.
    Replica is always computed but labelled fallback/on-request."""
    cnn_score = (cnn or {}).get("score")
    stale = bool((cnn or {}).get("staleCacheError")
                 or (cnn or {}).get("error"))
    if cnn_score is not None and not stale:
        return {"source": "cnn", "label": "CNN Fear & Greed",
                "score": cnn_score, "rating": (cnn or {}).get("rating"),
                "timestamp": (cnn or {}).get("timestamp"),
                "reason": "CNN available (primary default)",
                "cnnUnavailable": False}
    reason = ("CNN fetch failed; cache stale/missing — replica fallback"
              if stale else "CNN score unavailable — replica fallback")
    return {"source": "replica",
            "label": (replica or {}).get("label"),
            "score": (replica or {}).get("score"),
            "rating": (replica or {}).get("rating"),
            "timestamp": (replica or {}).get("asOf"),
            "reason": reason, "cnnUnavailable": True}
