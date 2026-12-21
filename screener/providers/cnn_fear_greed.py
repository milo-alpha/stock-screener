"""CNN Fear & Greed polling in Python (Sol Phase 3).

Python owns acquisition; readers never fetch upstream. Read path
serves the last-good vendor cache in a Phase 2 envelope and admits
(at most, single-flight) a poll job when stale/missing. The worker
is the only place CNN is contacted, through the shared ProviderGate
(1 in flight, spacing, durable 429 cooldown honouring Retry-After).
No in-request retries: the old requests Retry(429) session would
amplify against the gate, so the default transport is one urllib
request. A 200 carrying an observation no newer than the cached one
does not reset freshness. Errors/schema drift never overwrite
last-good. CNN stays primary; the replica remains fallback only.

Cadence (regular US hours, America/New_York; holiday calendar not
modelled -- labelled as such): market open 5min, weekday off-hours
30min, weekend 6h. Hard TTL 24h: past that, last-good is no longer
served as current. Kill switch: SCREENER_CNN_DISABLED=1.
"""
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

from .. import data as D
from ..sentiment_fetch import CNN_URL, _cnn_out, _cnn_time
from ..storage.envelopes import coverage, make_envelope
from ..storage.jobs import JobStore
from ..storage.provider_gate import (Cooldown, GateBusy, ProviderGate,
                                     parse_retry_after)
from ..storage.vendor_cache import VendorCache

PROVIDER = "cnn"
DATASET = "fear_greed"
JOB_KIND = "cnn_fear_greed"
SYMBOL = "_MARKET"
OPEN_CADENCE = 300.0        # 5min while market open
OFFHOURS_CADENCE = 1800.0   # 30min weekday off-hours
WEEKEND_CADENCE = 6 * 3600.0
HARD_TTL = 24 * 3600.0
GATE_SPACING = 30.0
NY = ZoneInfo("America/New_York")


class RateLimited(Exception):
    def __init__(self, retry_after=None):
        self.retry_after = retry_after
        super().__init__("cnn 429")


def disabled():
    return os.environ.get("SCREENER_CNN_DISABLED") == "1"


def is_market_open(epoch):
    """Regular session Mon-Fri 09:30-16:00 ET (holidays not modelled)."""
    local = datetime.fromtimestamp(epoch, NY)
    return local.weekday() < 5 and dtime(9, 30) <= local.time() < dtime(16, 0)


def cadence(epoch):
    local = datetime.fromtimestamp(epoch, NY)
    if local.weekday() >= 5:
        return WEEKEND_CADENCE
    return OPEN_CADENCE if is_market_open(epoch) else OFFHOURS_CADENCE


def _observed_epoch(payload):
    t = _cnn_time((payload or {}).get("timestamp"))
    return t.timestamp() if t else None


def validate_payload(payload):
    score = (payload or {}).get("score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 100:
        raise ValueError(f"CNN schema drift: bad score {score!r}")
    if _observed_epoch(payload) is None:
        raise ValueError("CNN schema drift: missing/unparseable timestamp")
    return payload


class FearGreedService:
    def __init__(self, conn, clock, transport=None):
        self.jobs = JobStore(conn, clock)
        self.gate = ProviderGate(conn, clock, spacing=GATE_SPACING)
        self.cache = VendorCache(conn, clock)
        self.clock = clock
        self.transport = transport or CnnTransport()

    @property
    def job_key(self):
        return f"{PROVIDER}:{DATASET}"

    # ------------------------------------------------------------ read path
    def read(self):
        """Envelope; never fetches inline. Stale serves last-good."""
        env = self.cache.get(PROVIDER, DATASET, SYMBOL)
        status = env["status"]
        if status == "fresh":
            return self._envelope("fresh", env)
        admitted = self._admit()
        if status == "stale":
            return self._envelope("stale", env, admitted=admitted)
        return make_envelope(
            DATASET, "pending" if not disabled() else "unavailable",
            source="CNN Fear & Greed Index (production.dataviz.cnn.io)",
            coverage=coverage(expected=1, actual=0),
            reason=("poll admitted" if admitted else
                    "disabled" if disabled() else "poll already scheduled"))

    def _envelope(self, status, env, admitted=None):
        data = dict(env["data"])
        if admitted is not None:
            data["refreshAdmitted"] = admitted
        return make_envelope(
            DATASET, status, data=data, source=data.get("source"),
            observed_at=_observed_epoch(env["data"]),
            fetched_at=env.get("fetchedAt"),
            coverage=coverage(expected=1, actual=1,
                              complete_through=env.get("reportDate")))

    def _admit(self, run_at=None):
        if disabled():
            return False
        now = self.clock()
        _, created = self.jobs.enqueue(
            self.job_key, JOB_KIND, {}, priority=50,
            run_at=now if run_at is None else run_at)
        if not created and run_at is None:
            # A future scheduled poll must not delay a stale read.
            self.jobs.expedite(self.job_key, now)
        return created

    def schedule_next(self):
        """Enqueue the next cadence poll (single-flight)."""
        return self._admit(run_at=self.clock() + cadence(self.clock()))

    # ---------------------------------------------------------- worker path
    def run_once(self):
        if disabled():
            return {"status": "disabled"}
        job = self.jobs.claim(kind=JOB_KIND)
        if job is None:
            return None
        try:
            token = self.gate.acquire(PROVIDER)
        except (Cooldown, GateBusy) as e:
            self.jobs.reschedule(job["id"], job["lease_token"], e.retry_at,
                                 error=type(e).__name__)
            return {"status": "gate_blocked", "retryAt": e.retry_at}
        try:
            payload = validate_payload(self.transport.fetch())
        except RateLimited as e:
            until = self.gate.record_429(PROVIDER, token, e.retry_after)
            self.jobs.reschedule(job["id"], job["lease_token"], until,
                                 error="rate_limited")
            return {"status": "rate_limited", "cooldownUntil": until}
        except Exception as e:  # timeout/schema/5xx: last-good untouched
            self.gate.release(PROVIDER, token, success=False)
            state = self.jobs.fail(job["id"], job["lease_token"], e)
            return {"status": "error", "jobState": state, "error": str(e)}
        self.gate.release(PROVIDER, token)
        cached = self.cache.get(PROVIDER, DATASET, SYMBOL)
        new_obs, old_obs = _observed_epoch(payload), _observed_epoch(
            cached.get("data"))
        if old_obs is not None and new_obs <= old_obs:
            # Same/older observation: do not reset freshness clocks.
            self.jobs.complete(job["id"], job["lease_token"])
            self.schedule_next()
            return {"status": "unchanged", "observedAt": new_obs}
        now = self.clock()
        self.cache.put_ok(
            PROVIDER, DATASET, SYMBOL, payload,
            report_date=datetime.fromtimestamp(
                new_obs, timezone.utc).date().isoformat(),
            soft=cadence(now), hard=HARD_TTL)
        self.jobs.complete(job["id"], job["lease_token"])
        self.schedule_next()
        return {"status": "ok", "score": payload["score"],
                "observedAt": new_obs, "nextPollIn": cadence(now)}


class CnnTransport:
    """One request, no retries (gate owns backoff). Browser UA: generic
    UA gets 418 from CNN (verified in sentiment_fetch)."""

    def __init__(self, timeout=20):
        self.timeout = timeout

    def fetch(self):
        req = urllib.request.Request(CNN_URL, headers={
            "User-Agent": D.UA_BROWSER, "Accept": "application/json",
            "Referer": "https://edition.cnn.com/markets/fear-and-greed"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                import time
                raise RateLimited(parse_retry_after(
                    e.headers.get("Retry-After"), time.time()))
            raise
        return _cnn_out(raw)
