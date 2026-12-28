"""Yahoo holders containment: DIAGNOSTICS ONLY (2026-12-26).

Sol/Neon consensus: SEC 13F is the primary/canonical ownership
source; Yahoo is demoted to diagnostics only -- never canonical,
never in any median/bucket, never a CAN SLIM I input, values
above 100% shown unclipped as diagnostic only. Zero routine
Yahoo jobs: schedule() enqueues nothing unless the caller
explicitly passes allow_routine=True (CLI requires
--allow-routine-yahoo); the default is a recorded no-op.
cancel_pending_routine_jobs() retires previously queued routine
jobs without running the worker.

Read path never calls Yahoo and never admits a job: it serves
the vendor cache (fresh/stale) and reports pending only when a
job was already queued. The gated worker (1 in flight,
1 req/5s, durable 429 cooldown) is the only Yahoo contact and
is not run routinely.

Kill switch: SCREENER_YAHOO_DISABLED=1 stops scheduling and the
worker; cached last-good data keeps serving until its hard TTL.

Transport is injected for tests. The default urllib transport mirrors
the panel's crumb+cookie quoteSummary flow; it is NOT live-verified
from the engine yet — verify before relying on it (429 behaviour is
handled either way).
"""
import json
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone

from ..storage.jobs import JobStore, StaleLease
from ..storage.provider_gate import ProviderGate, Cooldown, GateBusy, parse_retry_after
from ..storage.vendor_cache import VendorCache

PROVIDER = "yahoo"
DATASET = "holders"
JOB_KIND = "yahoo_holders"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MuseStockScreener/0.1"


class RateLimited(Exception):
    def __init__(self, retry_after=None):
        self.retry_after = retry_after
        super().__init__("yahoo 429")


class Unsupported(Exception):
    pass


class ConfirmedEmpty(Exception):
    pass


def disabled():
    return os.environ.get("SCREENER_YAHOO_DISABLED") == "1"


def job_key(symbol):
    return f"{PROVIDER}:{DATASET}:{symbol.upper()}"


class HoldersService:
    def __init__(self, conn, clock, transport=None,
                 heartbeat_interval=20.0):
        self.jobs = JobStore(conn, clock)
        self.gate = ProviderGate(conn, clock)
        self.cache = VendorCache(conn, clock)
        self.clock = clock
        self.transport = transport or YahooTransport()
        # Job+gate leases are 60s; a slow transport (cookie+crumb+
        # quoteSummary, 20s timeout each) can outlive them. A
        # heartbeat thread extends both while the fetch runs.
        self.heartbeat_interval = heartbeat_interval

    # ------------------------------------------------------------ read path
    def read(self, symbol):
        """Nonblocking envelope; NEVER enqueues (H4 scheduler-only)."""
        symbol = symbol.upper()
        env = self.cache.get(PROVIDER, DATASET, symbol)
        status = env["status"]
        scheduled = self.jobs.active_count(job_key(symbol)) > 0
        if status == "fresh":
            return {"status": "fresh", "symbol": symbol,
                    "scheduled": scheduled, **_public(env)}
        if status == "negative":
            return {"status": env["cacheStatus"], "symbol": symbol,
                    "data": None, "fetchedAt": env["fetchedAt"],
                    "scheduled": scheduled}
        if status == "stale":
            return {"status": "stale", "symbol": symbol,
                    "scheduled": scheduled, **_public(env)}
        # miss / expired: pending only if scheduler already queued it
        return {"status": "pending" if scheduled else "unavailable",
                "symbol": symbol, "data": None,
                "scheduled": scheduled,
                "reason": None if scheduled else "not_scheduled"}

    # ------------------------------------------------------- H4 scheduler
    def schedule(self, symbols, cycle_days=7.0, start_at=None,
                 force=False, allow_routine=False):
        """Routine sweep -- DISABLED by default (diagnostics only).

        Zero routine Yahoo jobs (2026-12-26 consensus): without
        explicit allow_routine=True this enqueues nothing and
        records the no-op. With it, the legacy scheduler-only
        sweep applies (fresh/negative skipped unless force,
        single-flight keys, gate/cooldown wins in the worker).
        """
        seen, ordered = set(), []
        for sym in symbols:
            sym = str(sym).strip().upper()
            if sym and sym not in seen:
                seen.add(sym); ordered.append(sym)
        start = self.clock() if start_at is None else start_at
        enqueued = already = skipped = 0
        run_ats = {}
        if not allow_routine:
            result = {"status": "routine_yahoo_disabled",
                      "symbols": len(ordered), "enqueued": 0,
                      "alreadyActive": 0,
                      "skipped": len(ordered),
                      "cycleDays": cycle_days,
                      "diagnosticOnly": True, "canonical": False,
                      "reason": "Yahoo demoted to diagnostics "
                                "only; zero routine jobs; pass "
                                "allow_routine=True explicitly "
                                "to enqueue"}
            self._record_schedule(result)
            return result
        if disabled():
            result = {"status": "disabled", "symbols": len(ordered),
                      "enqueued": 0, "alreadyActive": 0,
                      "skipped": len(ordered), "cycleDays": cycle_days}
            self._record_schedule(result)
            return result
        span = max(float(cycle_days), 0.0) * 86400.0
        for i, sym in enumerate(ordered):
            if not force and self.cache.get(
                    PROVIDER, DATASET, sym)["status"] in (
                    "fresh", "negative"):
                skipped += 1
                continue
            run_at = start + (span * i / len(ordered) if ordered else 0)
            _, created = self.jobs.enqueue(
                job_key(sym), JOB_KIND,
                {"symbol": sym, "scheduledBy": "holders-scheduler"},
                run_at=run_at)
            run_ats[sym] = run_at
            if created:
                enqueued += 1
            else:
                already += 1
        result = {"status": "scheduled", "symbols": len(ordered),
                  "enqueued": enqueued, "alreadyActive": already,
                  "skipped": skipped, "cycleDays": cycle_days,
                  "firstRunAt": min(run_ats.values()) if run_ats else None,
                  "lastRunAt": max(run_ats.values()) if run_ats else None}
        self._record_schedule(result)
        return result

    def _record_schedule(self, result):
        try:
            self.jobs.conn.execute(
                "INSERT INTO holders_schedule_runs(created_at,cycle_days,"
                "symbols,enqueued,already_active,skipped,disabled,"
                "detail_json) VALUES (?,?,?,?,?,?,?,?)",
                (self.clock(), result["cycleDays"], result["symbols"],
                 result["enqueued"], result["alreadyActive"],
                 result["skipped"],
                 1 if result["status"] == "disabled" else 0,
                 json.dumps(result)))
        except Exception:
            pass  # audit table is evidence, not a scheduling gate

    def schedule_universe(self, cycle_days=7.0, force=False,
                          allow_routine=False):
        """Schedule every active ticker (no-op unless allowed)."""
        rows = self.jobs.conn.execute(
            "SELECT id_value FROM security_identifiers "
            "WHERE id_type='ticker' AND valid_to IS NULL "
            "ORDER BY id_value").fetchall()
        return self.schedule([r[0] for r in rows],
                             cycle_days=cycle_days, force=force,
                             allow_routine=allow_routine)

    def cancel_pending_routine_jobs(self):
        """Retire pending routine Yahoo jobs; never runs worker.

        Pending yahoo_holders jobs are marked dead with the
        demotion reason. Done/failed history is untouched.
        """
        before = dict(self.jobs.conn.execute(
            "SELECT state,COUNT(*) FROM jobs WHERE kind=? "
            "GROUP BY state", (JOB_KIND,)).fetchall())
        cur = self.jobs.conn.execute(
            "UPDATE jobs SET state='dead',"
            "last_error='routine_yahoo_demoted_diagnostics_only',"
            "updated_at=? WHERE kind=? AND state='pending'",
            (self.clock(), JOB_KIND))
        after = dict(self.jobs.conn.execute(
            "SELECT state,COUNT(*) FROM jobs WHERE kind=? "
            "GROUP BY state", (JOB_KIND,)).fetchall())
        return {"status": "ok", "cancelledPending": cur.rowcount,
                "before": before, "after": after,
                "workerRun": False, "diagnosticOnly": True}

    # ---------------------------------------------------------- worker path
    def _heartbeat_loop(self, stop, job, token, path):
        """Extend job+gate leases from a side connection.

        sqlite connections are thread-bound, so file-backed DBs get
        a fresh connection here (path resolved on the main thread);
        :memory: DBs skip the thread -- fencing below still guards
        correctness.
        """
        if not path:
            return
        from ..storage.db import connect
        conn = connect(path)
        try:
            jobs, gate = JobStore(conn, self.clock), \
                ProviderGate(conn, self.clock)
            while not stop.wait(self.heartbeat_interval):
                try:
                    jobs.heartbeat(job["id"], job["lease_token"])
                    gate.heartbeat(PROVIDER, token)
                except Exception:
                    return  # lease lost; fencing handles the rest
        finally:
            conn.close()

    def run_once(self):
        """Process one due job. Returns a result dict, or None if idle.

        Ordering/fencing: cache writes happen only after a fenced
        job heartbeat proves this worker still owns the lease, the
        fenced complete/reschedule/fail follows, and the gate slot
        is released LAST -- never before cache+complete, which let
        the next worker fetch while this one was still writing, and
        a lease-lost worker previously wrote stale cache data and
        then crashed on StaleLease from complete().
        """
        if disabled():
            return {"status": "disabled"}
        job = self.jobs.claim(kind=JOB_KIND)
        if job is None:
            return None
        symbol = job["payload"]["symbol"]
        try:
            token = self.gate.acquire(PROVIDER)
        except (Cooldown, GateBusy) as e:
            # No upstream call made; retry when the gate opens.
            try:
                self.jobs.reschedule(job["id"], job["lease_token"],
                                     e.retry_at,
                                     error=type(e).__name__)
            except StaleLease:
                return {"status": "stale_lease", "symbol": symbol}
            return {"status": "gate_blocked", "symbol": symbol,
                    "retryAt": e.retry_at}
        gate_release = {"success": True, "skip": False}
        stop = threading.Event()
        beater = None
        if self.heartbeat_interval:
            try:
                rows = self.jobs.conn.execute(
                    "PRAGMA database_list").fetchall()
                db_path = rows[0][2] if rows else None
            except Exception:
                db_path = None
            beater = threading.Thread(
                target=self._heartbeat_loop,
                args=(stop, job, token, db_path), daemon=True)
            beater.start()
        try:
            try:
                payload = self.transport.fetch_holders(symbol)
            except RateLimited as e:
                # Cooldown recorded even if the slot was reclaimed
                # (provider_gate); reschedule is fenced.
                gate_release["skip"] = True  # record_429 owns slot
                until = self.gate.record_429(PROVIDER, token,
                                             e.retry_after)
                try:
                    self.jobs.reschedule(job["id"], job["lease_token"],
                                         until, error="rate_limited")
                except StaleLease:
                    return {"status": "stale_lease", "symbol": symbol,
                            "cooldownUntil": until}
                return {"status": "rate_limited", "symbol": symbol,
                        "cooldownUntil": until}
            except (Unsupported, ConfirmedEmpty) as e:
                status = ("unsupported" if isinstance(e, Unsupported)
                          else "confirmed_empty")
                try:
                    self.jobs.heartbeat(job["id"], job["lease_token"])
                except StaleLease:
                    return {"status": "stale_lease", "symbol": symbol}
                self.cache.put_negative(PROVIDER, DATASET, symbol,
                                        status)
                try:
                    self.jobs.complete(job["id"], job["lease_token"])
                except StaleLease:
                    return {"status": "stale_lease", "symbol": symbol}
                return {"status": status, "symbol": symbol}
            except Exception as e:  # timeout/parse/5xx: last-good kept
                gate_release["success"] = False
                try:
                    state = self.jobs.fail(job["id"],
                                           job["lease_token"], e)
                except StaleLease:
                    return {"status": "stale_lease", "symbol": symbol}
                gate_release["success"] = False
                return {"status": "error", "symbol": symbol,
                        "jobState": state, "error": str(e)}
            try:
                self.jobs.heartbeat(job["id"], job["lease_token"])
            except StaleLease:
                return {"status": "stale_lease", "symbol": symbol}
            self.cache.put_ok(PROVIDER, DATASET, symbol, payload,
                              report_date=payload.get("reportDate"))
            try:
                self.jobs.complete(job["id"], job["lease_token"])
            except StaleLease:
                return {"status": "stale_lease", "symbol": symbol}
            return {"status": "ok", "symbol": symbol}
        finally:
            stop.set()
            if beater is not None:
                beater.join(timeout=1.0)
            # Gate released last, fenced: a no-op if reclaimed.
            # Rate-limited path: record_429 already cleared the
            # slot / recorded cooldown; releasing success=True
            # would reset the cooldown level, so skip it there.
            if not gate_release["skip"]:
                self.gate.release(PROVIDER, token,
                                  success=gate_release["success"])


def _public(env):
    return {"data": env["data"], "reportDate": env.get("reportDate"),
            "fetchedAt": env.get("fetchedAt")}


class YahooTransport:
    """quoteSummary institutionOwnership+majorHoldersBreakdown via crumb.

    One logical lookup = cookie + crumb + quoteSummary; all of it happens
    inside the gate slot so session setup counts against the budget.
    """

    def __init__(self, timeout=20):
        self.timeout = timeout
        self._crumb = None
        self._cookie = None

    def _request(self, url, headers=None):
        req = urllib.request.Request(
            url, headers={"User-Agent": UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise RateLimited(parse_retry_after(
                    e.headers.get("Retry-After"), _now()))
            if e.code == 404:
                raise Unsupported(url)
            raise

    def _session(self):
        if self._crumb:
            return
        _, headers, _ = self._request("https://fc.yahoo.com")
        self._cookie = headers.get("Set-Cookie", "").split(";")[0]
        _, _, body = self._request(
            "https://query2.finance.yahoo.com/v1/test/getcrumb",
            {"Cookie": self._cookie})
        self._crumb = body.decode().strip()
        if not self._crumb:
            raise RuntimeError("empty yahoo crumb")

    def fetch_holders(self, symbol):
        self._session()
        # quoteSummary is the panel-proven route; keep modules minimal.
        url = (f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/"
               f"{symbol}?modules=institutionOwnership,majorHoldersBreakdown"
               f"&crumb={self._crumb}")
        _, _, body = self._request(url, {"Cookie": self._cookie})
        raw = json.loads(body)
        result = (raw.get("quoteSummary", {}).get("result") or [None])[0]
        if not result:
            raise ConfirmedEmpty(symbol)
        inst = result.get("institutionOwnership", {})
        owners = inst.get("ownershipList") or []
        breakdown = result.get("majorHoldersBreakdown", {})
        if not owners and not breakdown:
            raise ConfirmedEmpty(symbol)
        report_date = None
        if owners and owners[0].get("reportDate", {}).get("raw"):
            report_date = datetime.fromtimestamp(
                owners[0]["reportDate"]["raw"], timezone.utc).date().isoformat()
        def val(node):
            return (node or {}).get("raw")
        return {
            "reportDate": report_date,
            "institutionsCount": val(breakdown.get("institutionsCount")),
            "institutionsPercentHeld": val(
                breakdown.get("institutionsPercentHeld")),
            "institutionsFloatPercentHeld": val(
                breakdown.get("institutionsFloatPercentHeld")),
            "insidersPercentHeld": val(breakdown.get("insidersPercentHeld")),
            "topInstitutions": [
                {"organization": o.get("organization"),
                 "pctHeld": val(o.get("pctHeld")),
                 "position": val(o.get("position")),
                 "value": val(o.get("value")),
                 "pctChange": val(o.get("pctChange"))}
                for o in owners[:10]],
            "source": "Yahoo Finance quoteSummary (unofficial, fallback)",
        }


def _now():
    import time
    return time.time()


# ------------------------------------------------------ H4 containment
_SEC_NO_FALLBACK = {"available", "verified_zero", "not_yet_complete",
                    "mapping_ambiguous", "not_applicable"}


def display_fallback(sec_state, holders_env, deadline_passed=False,
                     permitted=True):
    """Contained Yahoo display fallback (Sol H4), or None.

    Eligible only for post-deadline, documented SEC-unavailable
    display with permitted use and a servable Yahoo envelope. The
    result is a separate display object: mergedIntoSec is always
    False and no SEC count/percentage/rank/rule input is touched.
    """
    if sec_state in _SEC_NO_FALLBACK or sec_state != "unavailable":
        return None
    if not deadline_passed or not permitted:
        return None
    if not holders_env or holders_env.get("status") not in (
            "fresh", "stale") or not holders_env.get("data"):
        return None
    return {"displayFallback": {
                "source": "Yahoo Finance holders (diagnostics "
                          "only, never canonical)",
                "diagnosticOnly": True, "canonical": False,
                "neverMedianBucketOrI": True,
                "status": holders_env["status"],
                "reportDate": holders_env.get("reportDate"),
                "fetchedAt": holders_env.get("fetchedAt"),
                "holders": holders_env["data"]},
            "mergedIntoSec": False,
            "diagnosticOnly": True, "canonical": False,
            "secState": sec_state}
