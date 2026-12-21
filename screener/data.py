"""Data layer: constituents snapshot, Yahoo daily bars, SEC EDGAR. Cached under data/.

Price basis: Yahoo chart `close` is split-adjusted, dividend NOT adjusted
(adjclose would include dividends) — matches FSD §3.2 provisional default.
Volume is raw as reported by Yahoo (split-adjusted by Yahoo historically).
"""
from __future__ import annotations
import hashlib, html, json, re, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA_BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MuseStockScreener/0.1"
UA_SEC = "MuseStockScreener/0.1 (research; contact: milom@muse.ai)"


def _get(url, ua, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _cache_json(path: Path, producer, offline=False):
    if path.exists():
        return json.loads(path.read_text()), True
    if offline:
        return None, False
    data = producer()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data, False


# ---------------------------------------------------------------- constituents
INDEX_SOURCES = {
    "SPX": ("S&P 500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", 400),
    "NDX": ("NASDAQ-100", "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies", 90),
    "DJI": ("Dow Jones Industrial Average",
            "https://en.wikipedia.org/wiki/List_of_Dow_Jones_Industrial_Average_companies", 25),
}


def _clean_cell(c):
    return html.unescape(re.sub(r"<[^>]+>", "", c)).strip()


def parse_constituents_table(raw, min_rows):
    """Parse the constituents table from a Wikipedia index page.

    Picks the first table whose header names a ticker/symbol column and a
    company/name column and which yields >= min_rows data rows. Sector is
    taken from a GICS Sector / Sector / Industry column when present.
    """
    for table in re.findall(r"<table[^>]*>(.*?)</table>", raw, re.S):
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S)
        if len(rows) < 2:
            continue
        header = [_clean_cell(c).lower()
                  for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", rows[0], re.S)]
        def col(*names):
            for i, h in enumerate(header):
                if any(n in h for n in names):
                    return i
            return None
        sym_i = col("ticker", "symbol")
        name_i = col("company", "security", "name")
        sector_i = col("gics sector", "sector", "industry")
        if sym_i is None or name_i is None:
            continue
        out, seen = [], set()
        for row in rows[1:]:
            cells = [_clean_cell(c)
                     for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
            if len(cells) <= max(sym_i, name_i) or not cells[sym_i]:
                continue
            raw_sym = cells[sym_i].split()[0]
            symbol = raw_sym.replace(".", "-")  # BRK.B -> BRK-B for Yahoo
            if symbol in seen or not re.fullmatch(r"[A-Z][A-Z0-9\-]{0,9}", symbol):
                continue
            seen.add(symbol)
            out.append({"symbol": symbol, "symbol_raw": raw_sym,
                        "name": cells[name_i],
                        "sector": cells[sector_i]
                        if sector_i is not None and len(cells) > sector_i
                        and cells[sector_i] else None})
        if len(out) >= min_rows:
            return out
    raise RuntimeError(f"no constituents table with >={min_rows} rows found")


def fetch_index_constituents(index, offline=False):
    """Wikipedia constituent snapshot for one index (SPX/NDX/DJI), date-cached."""
    label, url, min_rows = INDEX_SOURCES[index]
    today = date.today().isoformat()
    path = DATA / f"constituents_{index}_{today}.json"
    existing = sorted(DATA.glob(f"constituents_{index}_*.json"))
    if index == "SPX":  # legacy cache naming constituents_<date>.json
        existing += sorted(p for p in DATA.glob("constituents_*.json")
                           if re.fullmatch(r"constituents_\d{4}-\d{2}-\d{2}\.json", p.name))
        existing.sort()
    if offline and existing:
        return json.loads(existing[-1].read_text())
    if path.exists():
        return json.loads(path.read_text())

    def produce():
        raw = _get(url, UA_BROWSER).decode("utf-8", "replace")
        out = parse_constituents_table(raw, min_rows)
        if index == "NDX":
            # NDX page uses ICB sector labels; normalise to GICS names used by SPX/DJI
            icb_to_gics = {"Technology": "Information Technology",
                           "Telecommunications": "Communication Services",
                           "Basic Materials": "Materials"}
            for c in out:
                c["sector"] = icb_to_gics.get(c["sector"], c["sector"])
        return {"index": index, "source": f"Wikipedia {label} constituents",
                "retrievedAt": datetime.now(timezone.utc).isoformat(),
                "snapshotDate": today, "count": len(out), "constituents": out}
    data, _ = _cache_json(path, produce, offline)
    return data


def merge_universe(snaps):
    """Union+dedupe index snapshots by symbol; tag memberships.

    Order: SPX order first, then NDX-only, then DJI-only. Name/sector prefer
    the earliest index (SPX > NDX > DJI) that provides them; DJI 'Industry'
    is not GICS, so it only fills sector when nothing else does.
    """
    order, merged = [], {}
    for index in ("SPX", "NDX", "DJI"):
        for c in snaps[index]["constituents"]:
            s = c["symbol"]
            if s not in merged:
                merged[s] = {"symbol": s, "symbol_raw": c.get("symbol_raw", s),
                             "name": c.get("name"), "sector": c.get("sector"),
                             "indices": []}
                order.append(s)
            m = merged[s]
            if index not in m["indices"]:
                m["indices"].append(index)
            if not m["name"] and c.get("name"):
                m["name"] = c["name"]
            if index != "DJI" and c.get("sector"):
                if not m["sector"] or m.get("_sector_from_dji"):
                    m["sector"] = c["sector"]
                    m.pop("_sector_from_dji", None)
            elif index == "DJI" and c.get("sector") and not m["sector"]:
                m["sector"] = c["sector"]
                m["_sector_from_dji"] = True
    constituents = []
    for s in order:
        m = dict(merged[s])
        m.pop("_sector_from_dji", None)
        constituents.append(m)
    counts = {i: snaps[i]["count"] for i in snaps}
    overlap = {f"{a}&{b}": sum(1 for c in constituents
                               if a in c["indices"] and b in c["indices"])
               for a, b in (("SPX", "NDX"), ("SPX", "DJI"), ("NDX", "DJI"))}
    overlap["SPX&NDX&DJI"] = sum(1 for c in constituents if len(c["indices"]) == 3)
    new_vs_spx = [c["symbol"] for c in constituents if "SPX" not in c["indices"]]
    return {"constituents": constituents, "count": len(constituents),
            "indexCounts": counts, "overlap": overlap,
            "newVsSpx": new_vs_spx,
            "sources": {i: {"source": snaps[i].get("source"),
                            "snapshotDate": snaps[i].get("snapshotDate"),
                            "retrievedAt": snaps[i].get("retrievedAt"),
                            "count": snaps[i]["count"]} for i in snaps}}


def fetch_universe(offline=False):
    """SPX ∪ NDX ∪ DJI union universe with per-symbol index memberships."""
    snaps = {i: fetch_index_constituents(i, offline=offline)
             for i in ("SPX", "NDX", "DJI")}
    return merge_universe(snaps)


def fetch_constituents(offline=False):
    """Wikipedia S&P 500 list snapshot, cached with retrieval date."""
    today = date.today().isoformat()
    path = DATA / f"constituents_{today}.json"
    existing = sorted(p for p in DATA.glob("constituents_*.json")
                      if re.fullmatch(r"constituents_\d{4}-\d{2}-\d{2}\.json", p.name))
    if offline and existing:
        return json.loads(existing[-1].read_text())
    if path.exists():
        return json.loads(path.read_text())

    def produce():
        raw = _get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", UA_BROWSER).decode("utf-8", "replace")
        m = re.search(r'id="constituents".*?</table>', raw, re.S)
        if not m:
            raise RuntimeError("constituents table not found on Wikipedia page")
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(0), re.S)
        out = []
        for row in rows[1:]:
            cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
            if len(cells) < 4:
                continue
            clean = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in cells]
            symbol = clean[0].replace(".", "-")  # BRK.B -> BRK-B for Yahoo
            out.append({"symbol": symbol, "symbol_raw": clean[0], "name": clean[1],
                        "sector": clean[2] if len(clean) > 2 else None})
        if len(out) < 400:
            raise RuntimeError(f"only {len(out)} constituents parsed")
        return {"source": "Wikipedia List of S&P 500 companies",
                "retrievedAt": datetime.now(timezone.utc).isoformat(),
                "snapshotDate": today, "count": len(out), "constituents": out}
    data, _ = _cache_json(path, produce, offline)
    return data


# ---------------------------------------------------------------- Yahoo bars
def _yahoo_symbol(sym):
    return sym  # already BRK-B style


def fetch_bars(symbol, offline=False, range_="2y", refresh=False):
    """Returns dict {symbol, dates[], open,high,low,close,volume, provenance} or None.

    refresh=True (online scans) refetches and overwrites the cache so the
    scan advances to the latest session; on fetch failure the stale cache
    is returned rather than None when one exists.
    """
    path = DATA / "bars" / f"{symbol}.json"
    if refresh and not offline:
        try:
            data = _produce_bars(symbol, range_)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data))
            return data
        except Exception:
            if path.exists():
                return json.loads(path.read_text())
            return None
    try:
        data, _ = _cache_json(path, lambda: _produce_bars(symbol, range_), offline)
        return data
    except Exception:
        return None


def _produce_bars(symbol, range_="2y"):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{_yahoo_symbol(symbol)}"
           f"?range={range_}&interval=1d&events=div,splits")
    raw = json.loads(_get(url, UA_BROWSER))
    res = (raw.get("chart", {}).get("result") or [None])[0]
    if not res:
        raise RuntimeError(f"no chart result for {symbol}: {raw.get('chart',{}).get('error')}")
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    dates, o, h, l, c, v = [], [], [], [], [], []
    for i, t in enumerate(ts):
        if q["close"][i] is None:
            continue
        dates.append(datetime.fromtimestamp(t, timezone.utc).date().isoformat())
        o.append(q["open"][i]); h.append(q["high"][i]); l.append(q["low"][i])
        c.append(q["close"][i]); v.append(q["volume"][i])
    return {"symbol": symbol, "dates": dates, "open": o, "high": h, "low": l,
            "close": c, "volume": v,
            "provenance": {"source": "Yahoo Finance chart API",
                           "adjustment": "split-adjusted close, dividend not adjusted",
                           "currency": res.get("meta", {}).get("currency", "USD"),
                           "retrievedAt": datetime.now(timezone.utc).isoformat()}}


def fetch_all_bars(symbols, offline=False, workers=8):
    out = {}
    if offline:
        for s in symbols:
            b = fetch_bars(s, offline=True)
            if b: out[s] = b
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for s, b in zip(symbols, ex.map(lambda s: fetch_bars(s, refresh=True), symbols)):
            if b: out[s] = b
    return out


# ---------------------------------------------------------------- SEC EDGAR
def fetch_ticker_cik(offline=False):
    path = DATA / "sec_company_tickers.json"
    def produce():
        raw = json.loads(_get("https://www.sec.gov/files/company_tickers.json", UA_SEC))
        return {v["ticker"]: {"cik": v["cik_str"], "title": v["title"]} for v in raw.values()}
    data, _ = _cache_json(path, produce, offline)
    return data or {}


def fetch_eps_facts(symbol, cik, offline=False):
    """companyconcept EarningsPerShareDiluted, USD/shares facts. Cached per symbol."""
    path = DATA / "edgar" / f"{symbol}.json"
    def produce():
        url = (f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}"
               f"/us-gaap/EarningsPerShareDiluted.json")
        raw = json.loads(_get(url, UA_SEC))
        return {"symbol": symbol, "cik": cik,
                "facts": raw.get("units", {}).get("USD/shares", []),
                "retrievedAt": datetime.now(timezone.utc).isoformat()}
    try:
        data, _ = _cache_json(path, produce, offline)
        return (data or {}).get("facts", [])
    except urllib.error.HTTPError as e:
        if e.code == 404:  # concept not reported
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"symbol": symbol, "cik": cik, "facts": []}))
            return []
        return []
    except Exception:
        return []


def fetch_all_eps(symbols, ticker_cik, offline=False):
    """Sequential with small sleep (SEC fair access <=10 req/s; we stay well under)."""
    out = {}
    for s in symbols:
        info = ticker_cik.get(s) or ticker_cik.get(s.replace("-", "."))
        if not info:
            out[s] = []
            continue
        cached = (DATA / "edgar" / f"{s}.json").exists()
        out[s] = fetch_eps_facts(s, info["cik"], offline=offline)
        if not cached and not offline:
            time.sleep(0.12)
    return out


def snapshot_id(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- EDGAR 8-K catalyst proxy
def fetch_recent_8k(symbol, cik, offline=False):
    """Trimmed recent 8-K filings (date/items/accession) from submissions API.
    Cached per symbol. A filing is a verified event, NOT proof of catalyst."""
    path = DATA / "edgar8k" / f"{symbol}.json"
    def produce():
        raw = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", UA_SEC))
        f = (raw.get("filings") or {}).get("recent") or {}
        out = []
        for i, form in enumerate(f.get("form") or []):
            if form != "8-K":
                continue
            out.append({"filingDate": f["filingDate"][i],
                        "items": (f.get("items") or [None] * (i + 1))[i],
                        "accession": f["accessionNumber"][i]})
            if len(out) >= 10:
                break
        return {"symbol": symbol, "cik": cik, "filings8k": out,
                "retrievedAt": datetime.now(timezone.utc).isoformat()}
    try:
        data, _ = _cache_json(path, produce, offline)
        return (data or {}).get("filings8k", [])
    except Exception:
        return []


def fetch_all_8k(symbols, ticker_cik, offline=False):
    out = {}
    for s in symbols:
        info = ticker_cik.get(s) or ticker_cik.get(s.replace("-", "."))
        if not info:
            out[s] = []
            continue
        cached = (DATA / "edgar8k" / f"{s}.json").exists()
        out[s] = fetch_recent_8k(s, info["cik"], offline=offline)
        if not cached and not offline:
            time.sleep(0.12)
    return out
