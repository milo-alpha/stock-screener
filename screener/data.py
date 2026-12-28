"""Data layer: constituents snapshot, Yahoo daily bars, SEC EDGAR. Cached under data/.

Price basis: Yahoo chart `close` is split-adjusted, dividend NOT adjusted
(adjclose would include dividends) — matches FSD §3.2 provisional default.
Volume is raw as reported by Yahoo (split-adjusted by Yahoo historically).
"""
from __future__ import annotations
import hashlib, html, json, logging, os, re, threading, time
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA_BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MuseStockScreener/0.1"


def sec_ua():
    """SEC fair-access UA; contact env-driven for community use."""
    contact = os.environ.get("SCREENER_CONTACT_EMAIL", "milom@muse.ai")
    return f"MuseStockScreener/0.1 (research; contact: {contact})"


UA_SEC = sec_ua()  # back-compat snapshot; call sec_ua() for live env


def _get(url, ua, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# SEC cache classes (Sol Phase 4): immutable filing bytes never
# expire by time; mutable metadata/facts revalidate on a backstop
# TTL so EPS/8-K cannot silently freeze at first fetch (the old
# cache-forever bug). Discovery (ticker map) is mutable metadata.
SEC_CACHE_TTL = {"immutable": None, "discovery": 86400,
                 "metadata": 86400, "facts": 86400}


def cache_fresh(path: Path, ttl_seconds=None, now=None):
    if not path.exists():
        return False
    if ttl_seconds is None:
        return True
    age = (time.time() if now is None else now) - path.stat().st_mtime
    return age <= ttl_seconds


def _write_json_atomic(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def _cache_json(path: Path, producer, offline=False, ttl_seconds=None):
    """TTL-aware cache. Stale-on-error: a failed refresh returns the
    last-good copy (logged) instead of blanking evidence."""
    if cache_fresh(path, ttl_seconds):
        return json.loads(path.read_text()), True
    if offline:
        if path.exists():  # stale but labelled by caller provenance
            return json.loads(path.read_text()), True
        return None, False
    try:
        data = producer()
    except Exception as exc:
        if path.exists():
            log.warning("cache refresh failed for %s (%s: %s); "
                        "serving stale copy", path.name,
                        type(exc).__name__, exc)
            return json.loads(path.read_text()), True
        raise
    _write_json_atomic(path, data)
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



# ---------------------------------------------------------------- Yahoo bars

# ---------------------------------------------------------------- Yahoo gate
class YahooCooldown(Exception):
    """Bars gate in 429 cooldown / kill switch; serve stale, never send."""
    def __init__(self, retry_at, reason="cooldown"):
        self.retry_at = retry_at
        self.reason = reason
        super().__init__(f"yahoo bars {reason} until {retry_at}")


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class YahooBarsGate:
    """Bars-specific Yahoo transport gate (Sol Phase 1).

    Deliberately NOT the holders policy (1 req/5s would make a
    518-name scan ~43min): bars get spacing between request starts
    (default 0.25s, env SCREENER_YAHOO_BARS_SPACING), a worker cap
    (default 4, env SCREENER_YAHOO_BARS_WORKERS), durable 429
    cooldown honouring Retry-After (persisted under data/ so a
    restart cannot send during cooldown), and a kill switch
    (SCREENER_YAHOO_BARS_DISABLED=1). One shared gate for every
    bars call site, including sentiment/index refreshes.
    """

    def __init__(self, spacing=None, state_path=None, clock=time.time,
                 sleep=time.sleep):
        self._spacing = spacing
        self._state_path = state_path
        self.clock = clock
        self.sleep = sleep
        self._lock = threading.Lock()
        self._next_allowed = 0.0
        self._cooldown_until = 0.0
        self._loaded_path = None

    @property
    def spacing(self):
        return self._spacing if self._spacing is not None else \
            _env_float("SCREENER_YAHOO_BARS_SPACING", 0.25)

    @property
    def max_workers(self):
        return max(1, int(_env_float("SCREENER_YAHOO_BARS_WORKERS", 4)))

    @property
    def disabled(self):
        return os.environ.get("SCREENER_YAHOO_BARS_DISABLED") == "1"

    def _path(self):
        return self._state_path or (DATA / "yahoo_bars_gate.json")

    def _load(self):
        path = self._path()
        if self._loaded_path == path:
            return
        self._loaded_path = path
        if not path.exists():
            self._cooldown_until = 0.0
            return
        try:
            state = json.loads(path.read_text())
            until = float(state.get("cooldown_until") or 0)
            if not (until >= 0) or until != until:  # negative/NaN
                raise ValueError("cooldown_until invalid")
            self._cooldown_until = until
        except Exception as exc:
            # Fail closed: a corrupt gate file must not reset an
            # active 429 cooldown to zero (the old behaviour).
            # Assume a default cooldown from now; the corrupt file
            # is left in place as evidence until record_429
            # persists a fresh state over it.
            log.warning("yahoo bars gate state corrupt (%s); "
                        "failing closed with default cooldown", exc)
            self._cooldown_until = self.clock() + 600.0

    def _persist(self):
        try:
            _write_json_atomic(self._path(),
                               {"cooldown_until": self._cooldown_until})
        except Exception as exc:  # persistence failure must not send
            log.warning("yahoo gate state persist failed: %s", exc)

    def acquire(self):
        """Reserve a request start; raises YahooCooldown, else waits
        only for spacing (bounded by spacing, never cooldown)."""
        if self.disabled:
            raise YahooCooldown(None, "disabled")
        with self._lock:
            self._load()
            now = self.clock()
            if self._cooldown_until > now:
                raise YahooCooldown(self._cooldown_until)
            start = max(now, self._next_allowed)
            self._next_allowed = start + self.spacing
            wait = start - now
        if wait > 0:
            self.sleep(wait)
        return start

    def record_429(self, retry_after=None):
        from .storage.provider_gate import parse_retry_after
        delay = parse_retry_after(retry_after, self.clock()) \
            if isinstance(retry_after, str) else retry_after
        # Retry-After is a floor; default 10min, cap 6h (holders parity)
        delay = min(max(float(delay or 0), 600.0), 6 * 3600.0)
        with self._lock:
            self._load()
            self._cooldown_until = max(self._cooldown_until,
                                       self.clock() + delay)
            self._persist()
            until = self._cooldown_until
        log.warning("yahoo bars 429; cooldown until %s", until)
        return until

    def state(self):
        with self._lock:
            self._load()
            return {"disabled": self.disabled, "spacing": self.spacing,
                    "maxWorkers": self.max_workers,
                    "cooldownUntil": self._cooldown_until or None}


BARS_GATE = YahooBarsGate()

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
            _write_json_atomic(path, data)
            return data
        except Exception as exc:
            log.warning("yahoo bars fetch failed %s (%s: %s)%s", symbol,
                        type(exc).__name__, exc,
                        "; serving stale cache" if path.exists() else "")
            if path.exists():
                return json.loads(path.read_text())
            return None
    try:
        data, _ = _cache_json(path, lambda: _produce_bars(symbol, range_), offline)
        return data
    except Exception as exc:
        log.warning("yahoo bars fetch failed %s (%s: %s)", symbol,
                    type(exc).__name__, exc)
        return None


def _produce_bars(symbol, range_="2y"):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?range={range_}&interval=1d&events=div,splits")
    BARS_GATE.acquire()  # spacing/cooldown/kill-switch before send
    try:
        raw = json.loads(_get(url, UA_BROWSER))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            BARS_GATE.record_429(exc.headers.get("Retry-After")
                                 if exc.headers else None)
        raise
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
    capped = max(1, min(workers, BARS_GATE.max_workers))
    with ThreadPoolExecutor(max_workers=capped) as ex:
        for s, b in zip(symbols, ex.map(lambda s: fetch_bars(s, refresh=True), symbols)):
            if b: out[s] = b
    return out


# ---------------------------------------------------------------- SEC EDGAR
def fetch_ticker_cik(offline=False):
    path = DATA / "sec_company_tickers.json"
    def produce():
        raw = json.loads(_get("https://www.sec.gov/files/company_tickers.json", sec_ua()))
        return {v["ticker"]: {"cik": v["cik_str"], "title": v["title"]} for v in raw.values()}
    data, _ = _cache_json(path, produce, offline,
                          ttl_seconds=SEC_CACHE_TTL["discovery"])
    return data or {}


def fetch_eps_facts(symbol, cik, offline=False):
    """companyconcept EarningsPerShareDiluted, USD/shares facts. Cached per symbol."""
    path = DATA / "edgar" / f"{symbol}.json"
    def produce():
        url = (f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}"
               f"/us-gaap/EarningsPerShareDiluted.json")
        raw = json.loads(_get(url, sec_ua()))
        return {"symbol": symbol, "cik": cik,
                "facts": raw.get("units", {}).get("USD/shares", []),
                "retrievedAt": datetime.now(timezone.utc).isoformat()}
    try:
        data, _ = _cache_json(path, produce, offline,
                              ttl_seconds=SEC_CACHE_TTL["facts"])
        return (data or {}).get("facts", [])
    except urllib.error.HTTPError as e:
        if e.code == 404:  # concept not reported (negative cache, TTL'd)
            _write_json_atomic(path, {"symbol": symbol, "cik": cik,
                                      "facts": [],
                                      "retrievedAt": datetime.now(timezone.utc).isoformat()})
            return []
        log.warning("SEC EPS fetch failed %s HTTP %s", symbol, e.code)
        return []
    except Exception as exc:
        log.warning("SEC EPS fetch failed %s (%s: %s)", symbol,
                    type(exc).__name__, exc)
        return []


def fetch_all_eps(symbols, ticker_cik, offline=False):
    """Sequential with small sleep (SEC fair access <=10 req/s; we stay well under)."""
    out = {}
    for s in symbols:
        info = ticker_cik.get(s) or ticker_cik.get(s.replace("-", "."))
        if not info:
            out[s] = []
            continue
        cached = cache_fresh(DATA / "edgar" / f"{s}.json", SEC_CACHE_TTL["facts"])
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
        raw = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", sec_ua()))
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
        data, _ = _cache_json(path, produce, offline,
                              ttl_seconds=SEC_CACHE_TTL["metadata"])
        return (data or {}).get("filings8k", [])
    except Exception as exc:
        log.warning("SEC 8-K fetch failed %s (%s: %s)", symbol,
                    type(exc).__name__, exc)
        return []


def fetch_all_8k(symbols, ticker_cik, offline=False):
    out = {}
    for s in symbols:
        info = ticker_cik.get(s) or ticker_cik.get(s.replace("-", "."))
        if not info:
            out[s] = []
            continue
        cached = cache_fresh(DATA / "edgar8k" / f"{s}.json", SEC_CACHE_TTL["metadata"])
        out[s] = fetch_recent_8k(s, info["cik"], offline=offline)
        if not cached and not offline:
            time.sleep(0.12)
    return out
