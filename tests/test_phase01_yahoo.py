"""Phase 0-1 Yahoo containment tests (unittest, fake clock, stub transport).

Covers Neon's list adapted: concurrent duplicate enqueue, claim race,
lease fencing/reclaim, Retry-After delta + HTTP-date, restart-durable
cooldown + half-open probe, spacing/one-in-flight, TTL fresh/stale/hard,
last-good preservation, confirmed_empty vs error. H4 update:
100 cold opens admit 0 jobs; only the scheduler enqueues.
"""
import os
import threading
import unittest
from email.utils import formatdate

from screener.storage import connect, JobStore, ProviderGate, VendorCache
from screener.storage.clock import FakeClock
from screener.storage.jobs import StaleLease
from screener.storage.provider_gate import Cooldown, GateBusy, parse_retry_after
from screener.providers.yahoo_holders import (
    HoldersService, RateLimited, Unsupported, ConfirmedEmpty, job_key)

PAYLOAD = {"reportDate": "2026-09-30", "institutionsCount": 7809,
           "topInstitutions": []}


class StubTransport:
    def __init__(self, outcomes=None):
        self.calls = []
        self.outcomes = list(outcomes or [])

    def fetch_holders(self, symbol):
        self.calls.append(symbol)
        if self.outcomes:
            out = self.outcomes.pop(0)
            if isinstance(out, Exception):
                raise out
            return out
        return dict(PAYLOAD)


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.conn = connect(":memory:")
        self.transport = StubTransport()
        self.svc = HoldersService(self.conn, self.clock, self.transport)


class TestJobs(Base):
    def test_duplicate_enqueue_single_flight(self):
        jobs = JobStore(self.conn, self.clock)
        _, c1 = jobs.enqueue("k", "kind")
        _, c2 = jobs.enqueue("k", "kind")
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(jobs.active_count("k"), 1)

    def test_concurrent_enqueue_one_job(self):
        # separate connections to the same file DB race on the unique index
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        results = []

        def worker():
            conn = connect(path)
            results.append(JobStore(conn, self.clock).enqueue("k", "kind")[1])
            conn.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sum(results), 1)

    def test_claim_race_and_fencing(self):
        jobs = JobStore(self.conn, self.clock)
        jobs.enqueue("k", "kind")
        job = jobs.claim()
        self.assertIsNotNone(job)
        self.assertIsNone(jobs.claim())  # already running, lease valid
        with self.assertRaises(StaleLease):
            jobs.complete(job["id"], "wrong-token")
        jobs.complete(job["id"], job["lease_token"])
        self.assertEqual(jobs.get(job["id"])["state"], "done")

    def test_expired_lease_reclaim_fences_old_worker(self):
        jobs = JobStore(self.conn, self.clock)
        jobs.enqueue("k", "kind")
        first = jobs.claim()
        self.clock.advance(61)  # lease 60s expired
        second = jobs.claim()
        self.assertIsNotNone(second)
        self.assertNotEqual(first["lease_token"], second["lease_token"])
        with self.assertRaises(StaleLease):
            jobs.complete(first["id"], first["lease_token"])
        jobs.complete(second["id"], second["lease_token"])

    def test_fail_backoff_then_dead(self):
        jobs = JobStore(self.conn, self.clock)
        jid, _ = jobs.enqueue("k", "kind", max_attempts=2)
        job = jobs.claim()
        self.assertEqual(jobs.fail(job["id"], job["lease_token"], "boom"),
                         "pending")
        self.assertIsNone(jobs.claim())  # backoff not elapsed
        self.clock.advance(5)
        job = jobs.claim()
        self.assertEqual(jobs.fail(job["id"], job["lease_token"], "boom"),
                         "dead")
        self.assertEqual(jobs.get(jid)["state"], "dead")


class TestGate(Base):
    def test_spacing_and_one_inflight(self):
        gate = ProviderGate(self.conn, self.clock)
        token = gate.acquire("yahoo")
        with self.assertRaises(GateBusy):
            gate.acquire("yahoo")  # in flight
        gate.release("yahoo", token)
        with self.assertRaises(GateBusy):
            gate.acquire("yahoo")  # spacing 5s
        self.clock.advance(5)
        gate.acquire("yahoo")

    def test_retry_after_parsing(self):
        now = self.clock()
        self.assertEqual(parse_retry_after("120", now), 120.0)
        http_date = formatdate(now + 300, usegmt=True)
        self.assertAlmostEqual(parse_retry_after(http_date, now), 300, delta=2)
        self.assertIsNone(parse_retry_after("garbage", now))
        self.assertIsNone(parse_retry_after(None, now))

    def test_429_cooldown_durable_and_half_open(self):
        gate = ProviderGate(self.conn, self.clock)
        token = gate.acquire("yahoo")
        until = gate.record_429("yahoo", token, retry_after=120)
        # Retry-After is a floor: base backoff 600s wins over 120s
        self.assertEqual(until, self.clock() + 600)
        with self.assertRaises(Cooldown):
            gate.acquire("yahoo")
        # durable across a fresh gate object (restart)
        gate2 = ProviderGate(self.conn, self.clock)
        with self.assertRaises(Cooldown):
            gate2.acquire("yahoo")
        self.clock.advance(600)
        probe = gate2.acquire("yahoo")  # half-open probe
        gate2.release("yahoo", probe, success=True)
        self.assertEqual(gate2.state("yahoo")["cooldown_level"], 0)

    def test_429_retry_after_longer_than_backoff_and_doubling(self):
        gate = ProviderGate(self.conn, self.clock)
        token = gate.acquire("yahoo")
        until = gate.record_429("yahoo", token, retry_after=3600)
        self.assertEqual(until, self.clock() + 3600)
        self.clock.advance(3600)
        token = gate.acquire("yahoo")
        until = gate.record_429("yahoo", token)  # level 1 -> 1200s
        self.assertEqual(until, self.clock() + 1200)


class TestCache(Base):
    def test_ttl_fresh_stale_expired(self):
        cache = VendorCache(self.conn, self.clock)
        cache.put_ok("yahoo", "holders", "AAPL", PAYLOAD,
                     report_date="2026-09-30")
        self.assertEqual(cache.get("yahoo", "holders", "AAPL")["status"],
                         "fresh")
        self.clock.advance(7 * 86400 + 1)
        env = cache.get("yahoo", "holders", "AAPL")
        self.assertEqual(env["status"], "stale")
        self.assertEqual(env["data"]["institutionsCount"], 7809)
        self.clock.advance(23 * 86400)
        self.assertEqual(cache.get("yahoo", "holders", "AAPL")["status"],
                         "expired")

    def test_negative_ttls(self):
        cache = VendorCache(self.conn, self.clock)
        cache.put_negative("yahoo", "holders", "ZZZZ", "confirmed_empty")
        self.assertEqual(cache.get("yahoo", "holders", "ZZZZ")["status"],
                         "negative")
        self.clock.advance(86400 + 1)
        self.assertEqual(cache.get("yahoo", "holders", "ZZZZ")["status"],
                         "miss")


class TestService(Base):
    def test_100_cold_opens_admit_nothing_scheduler_enqueues(self):
        for _ in range(100):
            env = self.svc.read("AAPL")
            self.assertEqual(env["status"], "unavailable")
        self.assertEqual(self.svc.jobs.active_count(), 0)
        self.svc.schedule(["AAPL"], cycle_days=0, allow_routine=True)
        self.assertEqual(self.svc.read("AAPL")["status"], "pending")
        self.assertEqual(self.svc.jobs.active_count(job_key("AAPL")), 1)
        self.assertEqual(self.transport.calls, [])  # read never fetches
        res = self.svc.run_once()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(self.transport.calls, ["AAPL"])
        env = self.svc.read("AAPL")
        self.assertEqual(env["status"], "fresh")
        self.assertEqual(env["reportDate"], "2026-09-30")

    def test_stale_serves_last_good_reads_admit_nothing(self):
        self.svc.schedule(["AAPL"], cycle_days=0, force=True, allow_routine=True)
        self.svc.run_once()
        self.clock.advance(8 * 86400)  # past soft TTL
        for _ in range(10):
            env = self.svc.read("AAPL")
            self.assertEqual(env["status"], "stale")
            self.assertEqual(env["data"]["institutionsCount"], 7809)
        self.assertEqual(self.svc.jobs.active_count(), 0)
        self.svc.schedule(["AAPL"], cycle_days=0, allow_routine=True)
        self.assertEqual(self.svc.jobs.active_count(job_key("AAPL")), 1)

    def test_429_no_calls_during_cooldown_last_good_kept(self):
        self.svc.schedule(["AAPL"], cycle_days=0, force=True, allow_routine=True)
        self.svc.run_once()  # seed last-good
        self.clock.advance(8 * 86400)
        self.transport.outcomes = [RateLimited(retry_after=60)]
        self.svc.schedule(["AAPL"], cycle_days=0, force=True, allow_routine=True)
        res = self.svc.run_once()
        self.assertEqual(res["status"], "rate_limited")
        calls = len(self.transport.calls)
        # during cooldown: worker must not call transport again
        self.svc.schedule(["MSFT"], cycle_days=0, force=True, allow_routine=True)
        res = self.svc.run_once()
        self.assertEqual(res["status"], "gate_blocked")
        self.assertEqual(len(self.transport.calls), calls)
        # last-good still served stale, never overwritten by the 429
        env = self.svc.read("AAPL")
        self.assertEqual(env["status"], "stale")
        self.assertEqual(env["data"]["institutionsCount"], 7809)
        # after cooldown the probe goes through
        self.clock.advance(601)
        res = self.svc.run_once()
        self.assertIn(res["status"], ("ok", "gate_blocked"))
        if res["status"] == "gate_blocked":  # spacing after probe slot
            self.clock.advance(6)
            res = self.svc.run_once()
        self.assertEqual(res["status"], "ok")

    def test_error_preserves_last_good_and_backs_off(self):
        self.svc.schedule(["AAPL"], cycle_days=0, force=True, allow_routine=True)
        self.svc.run_once()
        self.clock.advance(8 * 86400)
        self.transport.outcomes = [RuntimeError("timeout")]
        self.svc.schedule(["AAPL"], cycle_days=0, force=True, allow_routine=True)
        res = self.svc.run_once()
        self.assertEqual(res["status"], "error")
        env = self.svc.read("AAPL")
        self.assertEqual(env["status"], "stale")
        self.assertEqual(env["data"]["institutionsCount"], 7809)

    def test_confirmed_empty_vs_unsupported(self):
        self.transport.outcomes = [ConfirmedEmpty(), Unsupported()]
        self.svc.schedule(["ZZZZ"], cycle_days=0, allow_routine=True)
        self.assertEqual(self.svc.run_once()["status"], "confirmed_empty")
        self.assertEqual(self.svc.read("ZZZZ")["status"], "confirmed_empty")
        self.clock.advance(6)  # gate spacing
        self.svc.schedule(["YYYY"], cycle_days=0, allow_routine=True)
        self.assertEqual(self.svc.run_once()["status"], "unsupported")
        self.assertEqual(self.svc.read("YYYY")["status"], "unsupported")
        # negative cache: scheduler skips, reads admit nothing
        self.assertEqual(self.svc.jobs.active_count(), 0)

    def test_kill_switch(self):
        os.environ["SCREENER_YAHOO_DISABLED"] = "1"
        try:
            env = self.svc.read("AAPL")
            self.assertEqual(env["status"], "unavailable")
            self.assertEqual(self.svc.jobs.active_count(), 0)
            self.assertEqual(self.svc.run_once()["status"], "disabled")
        finally:
            del os.environ["SCREENER_YAHOO_DISABLED"]


if __name__ == "__main__":
    unittest.main()
