"""API v1 read layer (Sol Phase 7, engine side).

Hybrid end state: Python owns data acquisition, this layer owns
delivery. Every section is an independent ``muse.envelope.v1``
envelope (fresh|stale|pending|unavailable|not_applicable), so one
stalled provider never blanks the screener or masquerades as zero
matches. Reads never fetch upstream: market/detail sections serve
published releases and last-good caches, admitting background jobs
where the provider services already do that (CNN, Yahoo holders).

Feature flag ``SCREENER_API_V1`` = off|shadow|on (default shadow):
- off:    every /v1 route except health returns 503 -- the instant
          rollback lever; the panel keeps its legacy path.
- shadow: v1 is served for comparison but is not authoritative;
          ``shadow_compare`` diffs v1 rows against a legacy payload
          and records the report before any panel cutover.
- on:     v1 authoritative (panel cutover itself is a later
          artifact edit; this module is the engine contract).

Rollback is a read-path change: flag off, or release-pointer swap
via ``rollback()`` / ``release-rollback`` CLI -- no data is
rewritten. There is deliberately no mutating HTTP route (no auth
story yet); rollback/shadow runs are operator CLI actions.
"""
import json
import os
from urllib.parse import parse_qs

from .edgar_archive import EdgarArchive
from .features import KEY_13F, KEY_FORM4, PinnedFeatureEngine
from .institutional import KEY_I
from .fundamentals_xbrl import FundamentalsStore
from .providers.cnn_fear_greed import FearGreedService
from .providers.yahoo_holders import HoldersService
from .storage.envelopes import coverage, make_envelope
from .storage.releases import (ReleaseStore,
                               ReleaseValidationError,
                               valid_release_id)
from .storage.securities import SecurityRegistry

API_VERSION = "muse.api.v1"
FLAG_ENV = "SCREENER_API_V1"
FLAGS = ("off", "shadow", "on")
DETAIL_INCLUDES = ("13f", "form4", "fundamentals", "holders",
                   "institutional", "ownership")


def flag_from_env(env=None):
    value = (env or os.environ).get(FLAG_ENV, "shadow").strip().lower()
    return value if value in FLAGS else "shadow"


class ApiV1:
    def __init__(self, conn, clock, releases_root=None, raw_dir=None,
                 flag=None, feature_config=None):
        self.conn = conn
        self.clock = clock
        self.flag = flag if flag in FLAGS else flag_from_env()
        self.releases = ReleaseStore(conn, clock, root=releases_root)
        self.registry = SecurityRegistry(conn, clock)
        self.archive = EdgarArchive(conn, clock, raw_dir=raw_dir)
        self.features = PinnedFeatureEngine(
            conn, clock, archive=self.archive, config=feature_config)
        self.fundamentals = FundamentalsStore(conn, clock)
        self.fear_greed = FearGreedService(conn, clock)
        self.holders = HoldersService(conn, clock)

    # ------------------------------------------------------------- routing
    def handle(self, method, path, query=None):
        """(status, headers, body dict). Pure dispatch, no sockets."""
        query = query or {}
        headers = {"X-Api-Version": API_VERSION,
                   "X-Api-Flag": self.flag,
                   "Content-Type": "application/json"}
        if method != "GET":
            return 405, headers, self._error("method_not_allowed",
                                             "read-only API")
        if path == "/v1/health":
            return 200, headers, {
                "schemaVersion": API_VERSION, "status": "ok",
                "flag": self.flag,
                "currentReleaseId": self.releases.current_id()}
        if self.flag == "off":
            return 503, headers, self._error(
                "feature_disabled",
                f"{FLAG_ENV}=off; legacy path remains authoritative")
        if path == "/v1/screener/current":
            return self._current(headers)
        if path.startswith("/v1/screener/releases/") and \
                path.endswith("/rows"):
            parts = path.split("/")
            # Exact shape only: extra/empty segments (incl. ".."
            # traversal) are a 404, never silently truncated to
            # parts[4] as before.
            if len(parts) != 6 or not valid_release_id(parts[4]):
                return 404, headers, self._error(
                    "release_not_retained", parts[4] if len(parts) > 4
                    else path)
            return self._rows(parts[4], query, headers)
        if path == "/v1/market":
            return 200, headers, self._market()
        if path.startswith("/v1/securities/") and \
                path.endswith("/details"):
            return self._details(path.split("/")[3], query, headers)
        return 404, headers, self._error("not_found", path)

    def _error(self, code, detail):
        return {"schemaVersion": API_VERSION,
                "error": {"code": code, "detail": detail},
                "flag": self.flag}

    def _meta(self):
        return {"schemaVersion": API_VERSION, "flag": self.flag,
                "authoritative": self.flag == "on"}

    # ------------------------------------------------------------ screener
    def _current(self, headers):
        current = self.releases.current()
        if current is None:
            body = {**self._meta(), "section": make_envelope(
                "screener_release", "unavailable",
                source="engine release store",
                reason="no_release_published")}
            return 404, headers, body
        manifest, payload = current["manifest"], current["payload"]
        headers["X-Release-Id"] = manifest["releaseId"]
        data = {"manifest": manifest,
                "asOf": payload.get("asOf"),
                "rowCount": len(payload.get("results",
                                            payload.get("rows", []))),
                "counts": payload.get("counts"),
                "pinnedFeatures": (payload.get("pinnedFeatures")
                                   or {}).get("summary")
                if isinstance(payload.get("pinnedFeatures"), dict)
                else None}
        body = {**self._meta(), "section": make_envelope(
            "screener_release", "fresh", data=data,
            source="engine release store (atomic pointer)",
            observed_at=payload.get("asOf"),
            coverage=coverage(
                expected=manifest["coverage"]["expected"],
                actual=manifest["coverage"]["actual"],
                complete_through=payload.get("asOf")),
            release_id=manifest["releaseId"])}
        if self.flag == "shadow":
            body["shadow"] = self.last_shadow_report()
        return 200, headers, body

    def _rows(self, release_id, query, headers):
        try:
            release = self.releases.get(release_id)
        except (ReleaseValidationError, FileNotFoundError, KeyError):
            return 404, headers, self._error(
                "release_not_retained", release_id)
        payload = release["payload"]
        rows = payload.get("results", payload.get("rows", []))
        try:
            offset = max(0, int(query.get("offset", ["0"])[0]))
            limit = query.get("limit", [None])[0]
            limit = len(rows) if limit is None else max(0, int(limit))
        except ValueError:
            return 400, headers, self._error(
                "bad_pagination", "offset/limit must be integers")
        symbol = query.get("symbol", [None])[0]
        if symbol:
            rows = [r for r in rows
                    if r.get("symbol") == symbol.upper()]
        page = rows[offset:offset + limit]
        headers["X-Release-Id"] = release_id
        body = {**self._meta(), "section": make_envelope(
            "screener_rows", "fresh",
            data={"releaseId": release_id, "asOf": payload.get("asOf"),
                  "total": len(rows), "offset": offset,
                  "rows": page},
            source="immutable release payload (hash-verified)",
            observed_at=payload.get("asOf"),
            coverage=coverage(expected=len(rows), actual=len(page),
                              complete_through=payload.get("asOf")),
            release_id=release_id)}
        return 200, headers, body

    # --------------------------------------------------------------- market
    def _market(self):
        """Independent sections; one failure never blanks the rest."""
        sections = {"fearGreed": self.fear_greed.read()}
        current = self.releases.current()
        if current is None:
            for name in ("indices", "movers", "volatility",
                         "sentiment"):
                sections[name] = make_envelope(
                    f"market_{name}", "unavailable",
                    source="engine release store",
                    reason="no_release_published")
            return {**self._meta(), "sections": sections}
        payload = current["payload"]
        as_of = payload.get("asOf")
        release_id = current["manifest"]["releaseId"]

        def snapshot_section(name, data, source):
            # Release-pinned market context is labelled stale: it is
            # as-of the scan session, not a live quote.
            if data is None:
                return make_envelope(
                    f"market_{name}", "unavailable", source=source,
                    reason="not_in_release", release_id=release_id)
            return make_envelope(
                f"market_{name}", "stale", data=data, source=source,
                observed_at=as_of, release_id=release_id,
                reason="release_snapshot_not_live")

        indices = payload.get("indices") or \
            (payload.get("dashboard") or {}).get("indices")
        sections["indices"] = snapshot_section(
            "indices", indices, "Yahoo Finance chart API via scan")
        sections["movers"] = snapshot_section(
            "movers", payload.get("movers"),
            "pool-internal movers from scan snapshot")
        vix_card = next((c for c in (indices or [])
                         if c.get("key") == "VIX"), None)
        sections["volatility"] = snapshot_section(
            "volatility",
            {"vix": (payload.get("sentiment") or {}).get("vix"),
             "vixCard": vix_card} if vix_card or
            (payload.get("sentiment") or {}).get("vix") else None,
            "Yahoo ^VIX via scan (Cboe tenor panel is panel-side)")
        sections["sentiment"] = snapshot_section(
            "sentiment", payload.get("sentiment"),
            "CNN primary / Muse replica fallback, scan-pinned")
        return {**self._meta(), "releaseId": release_id,
                "sections": sections}

    # -------------------------------------------------------------- details
    def _resolve_security(self, ident):
        security = self.registry.get(ident)
        if security is None:
            sid = self.registry.by_ticker(ident)
            security = self.registry.get(sid) if sid else None
        return security

    def _details(self, ident, query, headers):
        security = self._resolve_security(ident)
        if security is None:
            return 404, headers, self._error("security_not_found", ident)
        include_raw = query.get("include", [",".join(DETAIL_INCLUDES)])[0]
        include = [s.strip() for s in include_raw.split(",") if s.strip()]
        bad = [s for s in include if s not in DETAIL_INCLUDES]
        if bad:
            return 400, headers, self._error(
                "bad_include",
                f"unknown {bad}; allowed {list(DETAIL_INCLUDES)}")
        sid = security["security_id"]
        sections = {}
        feats = None  # computed lazily, shared by 13f/form4 sections
        for name in include:
            try:
                if name in ("13f", "form4", "institutional"):
                    if feats is None:
                        feats = self.features.compute_one(sid)
                    sections[name] = self._filing_section(
                        name, security, feats)
                elif name == "fundamentals":
                    cik = security.get("issuer_cik")
                    sections[name] = self.fundamentals.read(cik, sid) \
                        if cik else make_envelope(
                            "sec_fundamentals", "unavailable",
                            source="SEC EDGAR XBRL companyfacts",
                            reason="no_issuer_cik", security_id=sid)
                elif name == "ownership":
                    sections[name] = self._ownership_section(security)
                elif name == "holders":
                    sections[name] = self._holders_section(security)
            except Exception as exc:  # section isolation, honest state
                sections[name] = make_envelope(
                    f"detail_{name}", "unavailable",
                    reason=f"{type(exc).__name__}: {exc}",
                    security_id=sid)
        body = {**self._meta(),
                "security": {"securityId": sid,
                             "ticker": security.get("ticker"),
                             "name": security.get("name"),
                             "issuerCik": security.get("issuer_cik")},
                "sections": sections}
        return 200, headers, body

    def _filing_section(self, name, security, feats):
        sid = security["security_id"]
        key = {"13f": KEY_13F, "form4": KEY_FORM4}.get(name, KEY_I)
        feat = feats[key]
        # Latest (unpinned) feature evidence; the release-pinned
        # copy lives in the release rows / pinned_feature_releases.
        if feat["outcome"] == "unknown" and \
                feat["reason"] in ("no_cusip_figi_mapping",
                                   "insufficient_13f_periods",
                                   "no_issuer_cik",
                                   "coverage_incomplete_absence_not_evidence"):
            return make_envelope(
                {"13f": "sec13f_holdings",
                 "institutional": "institutional_sponsorship_i_v1"}.get(
                     name, "form4_insider"),
                "unavailable",
                source="SEC EDGAR Form 13F" if name in ("13f", "institutional")
                else "SEC EDGAR Form 4",
                coverage=feat["coverage"], reason=feat["reason"],
                security_id=sid)
        return make_envelope(
            {"13f": "sec13f_holdings",
             "institutional": "institutional_sponsorship_i_v1"}.get(
                 name, "form4_insider"),
            "fresh",
            data={"feature": feat, "evidence": feat["evidence"]},
            source="SEC EDGAR Form 13F" if name in ("13f", "institutional")
            else "SEC EDGAR Form 4",
            coverage=feat["coverage"], security_id=sid)

    def _ownership_section(self, security):
        # Pinned ownership diagnostic (Phase 0-2 + mandate proxy);
        # display-only, never gates CAN SLIM I, never scans
        # holdings_13f on read.
        from .ownership import read_ownership
        ticker = security.get("ticker")
        out = read_ownership(self.conn, ticker) if ticker else {
            "status": "unavailable", "reason": "no_ticker"}
        if out.get("status") != "ok":
            return make_envelope(
                "ownership_profile", "unavailable",
                source="SEC EDGAR Form 13F + XBRL shares "
                       "outstanding (materialized diagnostic)",
                reason=out.get("reason"),
                security_id=security["security_id"])
        result = out.pop("result")
        return make_envelope(
            "ownership_profile", "fresh",
            data={"run": out, "result": result},
            source="SEC EDGAR Form 13F + XBRL shares outstanding "
                   "(materialized diagnostic; mandate labels from "
                   "N-PORT evidence only)",
            observed_at=result.get("periodOfReport"),
            security_id=security["security_id"])

    def _holders_section(self, security):
        ticker = security.get("ticker")
        sid = security["security_id"]
        if not ticker:
            return make_envelope(
                "yahoo_holders", "unavailable",
                source="Yahoo Finance holders (fallback/descriptive)",
                reason="no_ticker", security_id=sid)
        raw = self.holders.read(ticker)  # H4: reads never enqueue
        status = raw["status"]
        if status in ("fresh", "stale"):
            return make_envelope(
                "yahoo_holders", status,
                data={"symbol": ticker, "holders": raw.get("data"),
                      "reportDate": raw.get("reportDate"),
                      "scheduled": raw.get("scheduled")},
                source="Yahoo Finance holders (fallback/descriptive; "
                       "13F is primary)",
                observed_at=raw.get("reportDate"),
                fetched_at=raw.get("fetchedAt"), security_id=sid)
        return make_envelope(
            "yahoo_holders",
            "pending" if status == "pending" else "unavailable",
            source="Yahoo Finance holders (fallback/descriptive; "
                   "13F is primary)",
            fetched_at=raw.get("fetchedAt"),
            reason=status if status != "pending" else
            "scheduler_queued",
            security_id=sid)

    # ------------------------------------------------- shadow + rollback
    @classmethod
    def _row_signature(cls, row):
        rs = row.get("rs") or {}
        close = row.get("close")
        # Legacy panel payload aliases: canSlim (camelCase) and
        # close rounded to 2dp. Normalise both sides so the shadow
        # gate diffs substance, not serialisation shape.
        can_slim = row.get("can_slim") or row.get("canSlim") or {}
        return {
            "close": round(close, 2) if isinstance(close, (int, float))
                     else close,
            "securityId": row.get("securityId"),
            "rsRating": rs.get("rating") if isinstance(rs, dict)
            else rs,
            "minervini": (row.get("minervini") or {}).get("status"),
            "canSlimRules": can_slim.get("rules"),
            "pinnedOutcomes": {
                k: v.get("outcome") for k, v in
                ((row.get("pinnedFeatures") or {}).get("features")
                 or {}).items()} or None,
        }

    def shadow_compare(self, legacy_payload=None, record=True):
        """Diff v1 current rows vs a legacy payload (default: the
        release payload itself, i.e. a self-consistency check).
        Supply the panel's legacy snapshot for a real cutover gate.
        """
        current = self.releases.current()
        if current is None:
            return {"verdict": "unavailable",
                    "reason": "no_release_published"}
        v1_rows = current["payload"].get(
            "results", current["payload"].get("rows", []))
        legacy = legacy_payload or current["payload"]
        legacy_rows = legacy.get("results", legacy.get("rows", []))
        v1 = {r["symbol"]: r for r in v1_rows if r.get("symbol")}
        leg = {r["symbol"]: r for r in legacy_rows if r.get("symbol")}
        diffs, field_counts, added_counts = [], {}, {}
        for symbol in sorted(set(v1) & set(leg)):
            a, b = self._row_signature(v1[symbol]), \
                self._row_signature(leg[symbol])
            for field in a:
                if a[field] == b[field]:
                    continue
                if b[field] is None and field in (
                        "securityId", "pinnedOutcomes"):
                    # Intended v1 additions the legacy payload never
                    # carried: reported, not a cutover-blocking diff.
                    added_counts[field] = added_counts.get(field, 0) + 1
                    continue
                field_counts[field] = field_counts.get(field, 0) + 1
                if len(diffs) < 50:
                    diffs.append({"symbol": symbol, "field": field,
                                      "v1": a[field], "legacy": b[field]})
        summary = {
            "releaseId": current["manifest"]["releaseId"],
            "legacyAsOf": legacy.get("asOf") or
                          (legacy.get("meta") or {}).get("asOf"),
            "v1AsOf": current["payload"].get("asOf"),
            "compared": len(set(v1) & set(leg)),
            "missingInV1": sorted(set(leg) - set(v1))[:50],
            "missingInLegacy": sorted(set(v1) - set(leg))[:50],
            "fieldDiffCounts": field_counts,
            "addedFieldCounts": added_counts,
            "diffCount": sum(field_counts.values()),
            "verdict": "match" if not field_counts
            and set(v1) == set(leg) else "diff",
            "flag": self.flag}
        if record:
            self.conn.execute(
                "INSERT INTO api_shadow_reports"
                "(created_at,mode,release_id,summary_json,diffs_json) "
                "VALUES (?,?,?,?,?)",
                (self.clock(), "shadow_compare",
                 summary["releaseId"],
                 json.dumps(summary, ensure_ascii=False),
                 json.dumps(diffs, ensure_ascii=False)))
        return {**summary, "diffs": diffs}

    def last_shadow_report(self):
        row = self.conn.execute(
            "SELECT summary_json FROM api_shadow_reports "
            "WHERE mode='shadow_compare' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return json.loads(row[0]) if row else None

    def rollback(self, release_id=None):
        """Operator rollback: pointer swap to a retained release
        (hash re-verified by ReleaseStore). Recorded for audit."""
        manifest = self.releases.rollback(release_id)
        self.conn.execute(
            "INSERT INTO api_shadow_reports"
            "(created_at,mode,release_id,summary_json,diffs_json) "
            "VALUES (?,?,?,?,?)",
            (self.clock(), "rollback", manifest["releaseId"],
             json.dumps({"rolledBackTo": manifest["releaseId"],
                         "asOf": manifest.get("asOf")}), "[]"))
        return manifest


def make_wsgi(api):
    """Stdlib WSGI adapter; serve via wsgiref or any WSGI host."""
    def app(environ, start_response):
        query = parse_qs(environ.get("QUERY_STRING", ""))
        status, headers, body = api.handle(
            environ.get("REQUEST_METHOD", "GET"),
            environ.get("PATH_INFO", "/"), query)
        payload = json.dumps(body, ensure_ascii=False).encode()
        start_response(f"{status} API",
                       list(headers.items()) +
                       [("Content-Length", str(len(payload)))])
        return [payload]
    return app
