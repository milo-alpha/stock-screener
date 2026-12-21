"""Sentiment FETCH layer: CNN Fear & Greed (primary) + FRED + immutable
input bundle. No index computation here — replica lives in
sentiment_replica.py and is fallback/on-request only (Karlos 2026-12-16)."""
from __future__ import annotations
import csv, io, json, os, shutil
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from . import data as D

CNN_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
CACHE = D.DATA / "fear_greed.json"
CNN_COMPONENT_KEYS = ["market_momentum_sp125", "stock_price_strength",
    "stock_price_breadth", "put_call_options", "market_volatility_vix_50",
    "junk_bond_demand", "safe_haven_demand"]


def _session():
    """requests Session with retry on 429/5xx (hybrid fetch design)."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=Retry(
        total=3, backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504])))
    return s


def _cnn_out(raw, retrieved_at=None):
    """Trimmed CNN cache dict from raw payload; component score+raw kept."""
    fg = raw.get("fear_and_greed") or {}
    hist = raw.get("fear_and_greed_historical") or {}
    points = []
    for pt in hist.get("data") or []:
        t, v = pt.get("x"), pt.get("y")
        try:
            points.append({"date": datetime.fromtimestamp(
                t / 1000 if t > 1e11 else t, timezone.utc).date().isoformat(),
                "score": round(float(v), 2)})
        except Exception:
            continue
    comps = {}
    for key in CNN_COMPONENT_KEYS + ["market_momentum_sp500",
                                     "market_volatility_vix"]:
        c = raw.get(key) or {}
        chist = []
        for pt in c.get("data") or []:
            t, v = pt.get("x"), pt.get("y")
            try:
                chist.append({"date": datetime.fromtimestamp(
                    t / 1000 if t > 1e11 else t,
                    timezone.utc).date().isoformat(), "raw": float(v)})
            except Exception:
                continue
        comps[key] = {"score": c.get("score"), "rating": c.get("rating"),
                      "history": chist}
    return {"source": "CNN Fear & Greed Index (production.dataviz.cnn.io)",
            "components": comps, "historyAll": points,
            "label": "CNN Fear & Greed", "isCnn": True,
            "score": fg.get("score"), "rating": fg.get("rating"),
            "timestamp": fg.get("timestamp"),
            "previousClose": fg.get("previous_close"),
            "previous1Week": fg.get("previous_1_week"),
            "previous1Month": fg.get("previous_1_month"),
            "previous1Year": fg.get("previous_1_year"),
            "history90": points[-90:],
            "retrievedAt": retrieved_at
            or datetime.now(timezone.utc).isoformat()}


def _fetch_cnn_raw(session=None):
    """Raw CNN payload bytes+dict. Full browser UA: generic UA gets 418."""
    s = session or _session()
    r = s.get(CNN_URL, timeout=(8, 40), headers={
        "User-Agent": D.UA_BROWSER, "Accept": "application/json",
        "Referer": "https://edition.cnn.com/markets/fear-and-greed"})
    r.raise_for_status()
    return r.content, r.json(), r.url


def fetch_fear_greed(offline=False):
    """Real CNN index. Cache trimmed payload; offline -> cache or None."""
    if CACHE.exists():
        cached = json.loads(CACHE.read_text())
        if offline:
            return cached
    elif offline:
        return None
    try:
        _, raw, _ = _fetch_cnn_raw()
        out = _cnn_out(raw)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(out, ensure_ascii=False))
        return out
    except Exception as e:
        if CACHE.exists():
            c = json.loads(CACHE.read_text()); c["staleCacheError"] = str(e); return c
        return {"source": "CNN Fear & Greed", "isCnn": True, "score": None,
                "error": str(e), "retrievedAt": datetime.now(timezone.utc).isoformat()}


FRED_CACHE = D.DATA / "fred_oas.json"
FRED_SERIES = ("BAMLH0A0HYM2", "BAMLC0A0CM")  # HY OAS, IG OAS (pp)
FRED_ALL_SERIES = ("SP500", "VIXCLS") + FRED_SERIES
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
FRED_INPUT_START = "2022-01-01"


def _parse_fred_csv(text):
    """fredgraph.csv -> [{date, hy, ig, spread}]; '.'/blank = missing."""
    import csv, io
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return []
    date_key = next((k for k in rows[0] if k and "date" in k.lower()), None)
    if date_key is None:
        return []
    out = []
    for r in rows:
        def _f(key):
            try:
                return float(r[key])
            except (KeyError, TypeError, ValueError):
                return None
        hy, ig = _f(FRED_SERIES[0]), _f(FRED_SERIES[1])
        if hy is None or ig is None or not r.get(date_key):
            continue
        out.append({"date": r[date_key][:10], "hy": hy, "ig": ig,
                    "spread": round(hy - ig, 4)})
    return sorted(out, key=lambda p: p["date"])


def parse_fred_series_csv(text, series_id):
    """One fredgraph.csv series -> [(date, value)] sorted, validated.

    '.'/blank = missing (skipped). Duplicate dates or no values = error."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValueError(f"Bad FRED series {series_id}: empty")
    date_key = next((k for k in rows[0] if k and "date" in k.lower()), None)
    if date_key is None or series_id not in rows[0]:
        raise ValueError(f"Bad FRED series {series_id}: columns {list(rows[0])}")
    seen, out = set(), []
    for r in rows:
        d = (r.get(date_key) or "")[:10]
        if not d:
            continue
        if d in seen:
            raise ValueError(f"Bad FRED series {series_id}: duplicate {d}")
        seen.add(d)
        try:
            out.append((d, float(r[series_id])))
        except (TypeError, ValueError):
            continue  # '.' missing
    if not out:
        raise ValueError(f"Bad FRED series {series_id}: no values")
    return sorted(out)


def _fetch_fred_series(session, series_id, start=FRED_INPUT_START):
    """Per-series fredgraph fetch (combined-id urllib fetch timed out;
    per-series via requests verified working 2026-12-16).

    No custom headers: FRED hangs (>30s read timeout) on our browser UA
    but answers in ~10s with requests' default headers (verified
    2026-12-16, same as the reviewed script which sent none)."""
    r = session.get(FRED_CSV_URL, timeout=(8, 40),
                    params={"id": series_id, "cosd": start})
    r.raise_for_status()
    return r.content, parse_fred_series_csv(
        r.content.decode("utf-8", "replace"), series_id), r.url


def _spread_points(hy_pts, ig_pts):
    ig = dict(ig_pts)
    return [{"date": d, "hy": hy, "ig": ig[d],
             "spread": round(hy - ig[d], 4)}
            for d, hy in hy_pts if d in ig]


def _fred_out(points, retrieved_at=None):
    return {"source": "FRED fredgraph.csv per-series (free, no key)",
            "series": list(FRED_SERIES),
            "definition": "ICE BofA HY OAS minus IG OAS, percentage points",
            "points": points,
            "retrievedAt": retrieved_at
            or datetime.now(timezone.utc).isoformat()}


def fetch_fred_oas(offline=False):
    """FRED HY-IG OAS spread, cached in data/fred_oas.json.

    Offline -> cache or None. Online fetch failure -> stale cache if any,
    else None (caller falls back to labelled HYG/IEF proxy)."""
    cached = None
    if FRED_CACHE.exists():
        try:
            cached = json.loads(FRED_CACHE.read_text())
        except Exception:
            cached = None
    if offline:
        return cached
    try:
        s = _session()
        _, hy, _ = _fetch_fred_series(s, FRED_SERIES[0])
        _, ig, _ = _fetch_fred_series(s, FRED_SERIES[1])
        points = _spread_points(hy, ig)
        if len(points) < 60:
            raise ValueError(f"FRED spread too few points: {len(points)}")
        out = _fred_out(points)
        FRED_CACHE.parent.mkdir(parents=True, exist_ok=True)
        FRED_CACHE.write_text(json.dumps(out, ensure_ascii=False))
        return out
    except Exception as e:
        if cached:
            cached = dict(cached); cached["staleCacheError"] = str(e)
            return cached
        return None


# ------------------------------------------------- hybrid immutable bundle
BUNDLES_DIR = D.DATA / "bundles"
_ETF_SYMBOLS = ("SPY", "IEF", "HYG", "TLT")


def _cnn_time(x):
    """CNN timestamp (epoch ms/s or ISO) -> aware UTC datetime or None."""
    if x is None:
        return None
    try:
        if isinstance(x, (int, float)):
            return datetime.fromtimestamp(
                x / 1000 if x > 1e11 else x, timezone.utc)
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _write_csv(path, rows, fields):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def parse_cnn(raw, out_dir, retrieved_at):
    """Write cnn_current/history_long/daily_long CSVs from raw payload.

    Daily rows = midnight-labelled points (UTC midnight = US session
    label); non-midnight points dated in America/New_York. Daily dedupe
    (series, date) keep last. Raises if no midnight composite."""
    out_dir = Path(out_dir)
    current, points = [], []
    ny = ZoneInfo("America/New_York")
    for key, obj in (raw or {}).items():
        if not isinstance(obj, dict):
            continue
        if "score" in obj:
            t = _cnn_time(obj.get("timestamp"))
            current.append({"series": key, "score": obj.get("score"),
                            "rating": obj.get("rating"),
                            "source_at": t.isoformat() if t else "",
                            "retrieved_at": retrieved_at})
        for row in obj.get("data") or []:
            if not isinstance(row, dict):
                continue
            t = _cnn_time(row.get("x"))
            if t is None:
                continue
            daily = (t.hour, t.minute, t.second, t.microsecond) == (0, 0, 0, 0)
            try:
                value = float(row.get("y"))
            except (TypeError, ValueError):
                value = ""
            points.append({
                "series": key, "source_at": t.isoformat(),
                "date": (t if daily else t.astimezone(ny)).date().isoformat(),
                "midnight": daily, "value": value,
                "rating": row.get("rating") or "",
                "retrieved_at": retrieved_at})
    if not points:
        raise ValueError("CNN chart data missing")
    daily_map = {}
    for p in points:
        if p["midnight"]:
            daily_map[(p["series"], p["date"])] = p  # keep last
    daily = [daily_map[k] for k in sorted(daily_map)]
    if not any(p["series"] == "fear_and_greed_historical"
               and p["value"] != "" for p in daily):
        raise ValueError("No midnight-labelled CNN composite; "
                         "inspect raw snapshot")
    _write_csv(out_dir / "cnn_current.csv", current,
               ["series", "score", "rating", "source_at", "retrieved_at"])
    fields = ["series", "source_at", "date", "midnight", "value",
              "rating", "retrieved_at"]
    _write_csv(out_dir / "cnn_history_long.csv", points, fields)
    _write_csv(out_dir / "cnn_daily_long.csv", daily, fields)
    return {"currentSeries": len(current), "historyPoints": len(points),
            "dailyPoints": len(daily),
            "dailySeries": sorted({p["series"] for p in daily})}


def create_input_bundle(out_dir=None, input_start=FRED_INPUT_START,
                        session=None, etf_bars=None, now=None):
    """Fetch CNN + FRED (+ETF closes) into an immutable bundle dir.

    data/bundles/<UTC timestamp>/ with raw cnn_snapshot.json, CNN long
    CSVs, per-series FRED CSVs, market_inputs.csv, manifest.json.
    Fatal: CNN, HY, IG. SP500/VIXCLS/ETF failures recorded in manifest
    errors, not fatal. Built in a temp dir, renamed on success only;
    caches (fear_greed.json, fred_oas.json) refreshed from the bundle.
    Returns {bundleDir, manifest, cnn, fred}. Raises on fatal failure."""
    started = now or datetime.now(timezone.utc)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    final = Path(out_dir) if out_dir else BUNDLES_DIR / stamp
    if final.exists():  # immutable: never overwrite an existing bundle
        final = final.with_name(final.name + f"-{os.getpid()}")
    tmp = final.with_name(".tmp-" + final.name + f"-{os.getpid()}")
    tmp.mkdir(parents=True, exist_ok=False)
    sources, errors, counts = {}, {}, {}
    s = session or _session()
    try:
        raw_bytes, raw, url = _fetch_cnn_raw(s)
        (tmp / "cnn_snapshot.json").write_bytes(raw_bytes)
        sources["CNN"] = url
        retrieved = datetime.now(timezone.utc).isoformat()
        counts["cnn"] = parse_cnn(raw, tmp, retrieved)
        cnn = _cnn_out(raw, retrieved_at=retrieved)

        fred_cols = {}
        if session is not None:  # injected (tests): sequential
            fetched = {}
            for sid in FRED_ALL_SERIES:
                try:
                    fetched[sid] = _fetch_fred_series(s, sid, input_start)
                except Exception as e:
                    fetched[sid] = e
        else:  # live: parallel, own session per thread (~10s/series)
            from concurrent.futures import ThreadPoolExecutor
            def _one(sid):
                try:
                    return sid, _fetch_fred_series(_session(), sid,
                                                   input_start)
                except Exception as e:
                    return sid, e
            with ThreadPoolExecutor(max_workers=4) as ex:
                fetched = dict(ex.map(_one, FRED_ALL_SERIES))
        for sid in FRED_ALL_SERIES:
            got = fetched[sid]
            if isinstance(got, Exception):
                if sid in FRED_SERIES:
                    raise got
                errors[sid] = str(got)
                continue
            content, pts, url = got
            (tmp / f"{sid}.csv").write_bytes(content)
            sources[sid] = url
            fred_cols[sid] = dict(pts)
            counts[sid] = len(pts)
        points = _spread_points(sorted(fred_cols[FRED_SERIES[0]].items()),
                                sorted(fred_cols[FRED_SERIES[1]].items()))
        if len(points) < 60:
            raise ValueError(f"FRED spread too few points: {len(points)}")
        fred = _fred_out(points, retrieved_at=retrieved)
        spread = {p["date"]: p["spread"] for p in points}

        etf_cols = {}
        for sym in _ETF_SYMBOLS:
            bars = (etf_bars or {}).get(sym)
            if bars is None and etf_bars is None:
                # refresh: bundle is an immutable snapshot of *current*
                # inputs; cache-forever ETF bars would silently stale it
                bars = D.fetch_bars(sym, offline=False, refresh=True)
            if not bars or not bars.get("dates"):
                errors[sym] = "Yahoo bars unavailable"
                continue
            col = {d: c for d, c in zip(bars["dates"], bars["close"])
                   if c is not None}
            etf_cols[sym] = col
            _write_csv(tmp / f"{sym}.csv",
                       [{"date": d, "close": col[d]} for d in sorted(col)],
                       ["date", "close"])
            sources[sym] = ("Yahoo Finance chart API via screener.data "
                            "(split-adjusted close)")
            counts[sym] = len(col)

        cols = {**fred_cols, "HY_IG_SPREAD": spread, **etf_cols}
        col_names = [c for c in ("SP500", "VIXCLS") + FRED_SERIES
                     + ("HY_IG_SPREAD",) + _ETF_SYMBOLS if c in cols]
        all_dates = sorted(set().union(*[set(cols[c]) for c in col_names]))
        _write_csv(tmp / "market_inputs.csv",
                   [{"date": d, **{c: cols[c].get(d, "") for c in col_names}}
                    for d in all_dates],
                   ["date"] + col_names)
        counts["marketInputRows"] = len(all_dates)

        manifest = {"bundle": final.name,
                    "retrievedStarted": started.isoformat(),
                    "retrievedFinished": datetime.now(timezone.utc).isoformat(),
                    "inputStart": input_start,
                    "dateConvention": "US session labels; CNN daily = "
                                      "midnight-labelled points",
                    "sources": sources, "errors": errors, "counts": counts,
                    "files": sorted(p.name for p in tmp.iterdir())
                    + ["manifest.json"]}
        (tmp / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2))
        tmp.rename(final)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cnn, ensure_ascii=False))
    FRED_CACHE.write_text(json.dumps(fred, ensure_ascii=False))
    return {"bundleDir": str(final), "manifest": manifest,
            "cnn": cnn, "fred": fred}


def _read_cache(path):
    try:
        return json.loads(path.read_text()) if path.exists() else None
    except Exception:
        return None


def fetch_sentiment_inputs(offline=False):
    """{cnn, fred, bundle} for scan. Online: immutable bundle first;
    bundle failure falls back to existing caches (never breaks scan)."""
    if offline:
        return {"cnn": fetch_fear_greed(offline=True),
                "fred": fetch_fred_oas(offline=True),
                "bundle": {"offline": True, "fallback": "cache"}}
    try:
        b = create_input_bundle()
        m = b["manifest"]
        return {"cnn": b["cnn"], "fred": b["fred"],
                "bundle": {"path": b["bundleDir"],
                           "retrievedStarted": m["retrievedStarted"],
                           "retrievedFinished": m["retrievedFinished"],
                           "sources": m["sources"], "errors": m["errors"],
                           "counts": m["counts"]}}
    except Exception as e:
        cnn = _read_cache(CACHE)
        if cnn is not None:
            cnn = dict(cnn); cnn["staleCacheError"] = f"bundle: {e}"
        else:
            cnn = {"source": "CNN Fear & Greed", "isCnn": True,
                   "score": None, "error": f"bundle: {e}",
                   "retrievedAt": datetime.now(timezone.utc).isoformat()}
        fred = _read_cache(FRED_CACHE)
        if fred is not None:
            fred = dict(fred); fred["staleCacheError"] = f"bundle: {e}"
        return {"cnn": cnn, "fred": fred,
                "bundle": {"fallback": "cache", "error": str(e)}}
