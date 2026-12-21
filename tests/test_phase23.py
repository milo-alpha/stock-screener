"""Phase 2 (stable IDs/envelopes/atomic releases) + Phase 3 (CNN poll)."""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from screener.providers.cnn_fear_greed import (
    FearGreedService, RateLimited, cadence, is_market_open)
from screener.storage import (AmbiguousIdentity, ReleaseStore,
                              ReleaseValidationError, SecurityRegistry,
                              connect, make_envelope, validate_envelope)
from screener.storage.clock import FakeClock

NY = ZoneInfo("America/New_York")


def epoch(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=NY).timestamp()


class Phase2Securities(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.reg = SecurityRegistry(connect(":memory:"), self.clock)

    def test_stable_across_resync_and_share_classes_distinct(self):
        universe = [{"symbol": "GOOG", "name": "Alphabet C"},
                    {"symbol": "GOOGL", "name": "Alphabet A"},
                    {"symbol": "BRK-B", "name": "Berkshire B"}]
        cik = {"GOOG": {"cik": 1652044}, "GOOGL": {"cik": 1652044},
               "BRK-B": {"cik": 1067983}}
        first = self.reg.sync(universe, cik)
        self.assertEqual(len(set(first.values())), 3)  # same CIK != same sec
        self.clock.advance(86400)
        self.assertEqual(self.reg.sync(universe, cik), first)
        self.assertEqual(self.reg.count(), 3)

    def test_rename_keeps_id_ticker_reuse_gets_new(self):
        first = self.reg.sync([{"symbol": "FB", "name": "Meta"}],
                              {"FB": {"cik": 1326801}})
        renamed = self.reg.sync([{"symbol": "META", "name": "Meta"}],
                                {"META": {"cik": 1326801}})
        self.assertEqual(renamed["META"], first["FB"])
        self.assertIsNone(self.reg.by_ticker("FB"))
        # FB reused by a different issuer: new identity, old one intact.
        reused = self.reg.sync(
            [{"symbol": "META", "name": "Meta"},
             {"symbol": "FB", "name": "Other Co"}],
            {"META": {"cik": 1326801}, "FB": {"cik": 999999}})
        self.assertNotEqual(reused["FB"], first["FB"])
        self.assertEqual(reused["META"], first["FB"])

    def test_strong_id_match_and_conflict_raises_atomically(self):
        first = self.reg.sync(
            [{"symbol": "AAA", "cusip": "000000001", "figi": "BBG1"},
             {"symbol": "BBB", "cusip": "000000002", "figi": "BBG2"}])
        again = self.reg.sync(
            [{"symbol": "ZZZ", "cusip": "000000001", "figi": "BBG1"}])
        self.assertEqual(again["ZZZ"], first["AAA"])  # rename via CUSIP/FIGI
        with self.assertRaises(AmbiguousIdentity):
            self.reg.sync([{"symbol": "CCC", "cusip": "000000001",
                            "figi": "BBG2"}])
        self.assertIsNone(self.reg.by_ticker("CCC"))  # rolled back


class Phase2Envelope(unittest.TestCase):
    def test_envelope_invariants(self):
        env = make_envelope("fear_greed", "fresh", data={"score": 1},
                            observed_at=1000, fetched_at=2000)
        self.assertNotEqual(env["observedAt"], env["fetchedAt"])
        with self.assertRaises(ValueError):
            make_envelope("x", "fresh", data=None)
        with self.assertRaises(ValueError):
            make_envelope("x", "pending", data={"score": 1})
        with self.assertRaises(ValueError):
            validate_envelope({"schemaVersion": "nope", "dataset": "x",
                               "status": "fresh", "data": {}})


def payload(as_of, closes):
    return {"asOf": as_of, "seriesSnapshotId": f"snap-{as_of}",
            "results": [{"symbol": s, "close": c,
                         "securityId": f"SEC{i:06d}"}
                        for i, (s, c) in enumerate(closes.items(), 1)]}


class Phase2Releases(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReleaseStore(connect(":memory:"), self.clock,
                                  root=Path(self.tmp.name) / "releases")

    def tearDown(self):
        self.tmp.cleanup()

    def test_publish_swap_rollback_toggle(self):
        a = self.store.publish(payload("2026-12-18", {"AAPL": 1, "MSFT": 2}))
        self.clock.advance(60)
        b = self.store.publish(payload("2026-12-19", {"AAPL": 3, "MSFT": 4}))
        self.assertEqual(self.store.current_id(), b["releaseId"])
        self.assertEqual(self.store.previous_id(), a["releaseId"])
        self.assertEqual(
            self.store.current()["payload"]["results"][0]["close"], 3)
        self.store.rollback()
        self.assertEqual(self.store.current_id(), a["releaseId"])
        self.store.rollback()  # toggles back
        self.assertEqual(self.store.current_id(), b["releaseId"])

    def test_validation_failure_leaves_pointer_untouched(self):
        a = self.store.publish(payload("2026-12-18", {"AAPL": 1, "MSFT": 2}))
        bad = payload("2026-12-19", {"AAPL": None, "MSFT": None})
        with self.assertRaises(ReleaseValidationError):
            self.store.publish(bad, expected_count=2)
        dup = payload("2026-12-19", {"AAPL": 1})
        dup["results"].append(dict(dup["results"][0]))
        with self.assertRaises(ReleaseValidationError):
            self.store.publish(dup)
        self.assertEqual(self.store.current_id(), a["releaseId"])
        self.assertEqual(len(self.store.list()), 1)

    def test_keep_five_and_hash_verified_rollback(self):
        ids = []
        for day in range(18, 25):  # 7 releases
            self.clock.advance(60)
            ids.append(self.store.publish(
                payload(f"2026-12-{day}", {"AAPL": day}))["releaseId"])
        self.assertEqual(len(self.store.list()), 5)
        self.assertEqual(self.store.current_id(), ids[-1])
        with self.assertRaises(ReleaseValidationError):
            self.store.rollback(ids[0])  # pruned
        # Corrupt a retained payload: rollback must refuse.
        victim = Path(self.tmp.name) / "releases" / ids[-2] / "payload.json"
        victim.write_text("{}")
        with self.assertRaises(ReleaseValidationError):
            self.store.rollback(ids[-2])
        self.assertEqual(self.store.current_id(), ids[-1])


class StubCnn:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def fetch(self):
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def cnn_payload(score, observed_epoch):
    return {"score": score, "rating": "fear", "timestamp": observed_epoch * 1000,
            "source": "CNN Fear & Greed Index (production.dataviz.cnn.io)",
            "components": {}, "history90": []}


class Phase3Cnn(unittest.TestCase):
    def setUp(self):
        os.environ.pop("SCREENER_CNN_DISABLED", None)
        # Mon 2026-12-21 10:00 ET: market open.
        self.clock = FakeClock(epoch(2026, 12, 21, 10))
        self.conn = connect(":memory:")

    def svc(self, stub):
        return FearGreedService(self.conn, self.clock, transport=stub)

    def test_cadence_market_hours(self):
        self.assertTrue(is_market_open(epoch(2026, 12, 21, 10)))   # Mon
        self.assertFalse(is_market_open(epoch(2026, 12, 21, 17)))
        self.assertFalse(is_market_open(epoch(2026, 12, 19, 10)))  # Sat
        self.assertEqual(cadence(epoch(2026, 12, 21, 10)), 300)
        self.assertEqual(cadence(epoch(2026, 12, 21, 17)), 1800)
        self.assertEqual(cadence(epoch(2026, 12, 19, 10)), 6 * 3600)

    def test_read_never_fetches_worker_polls_and_schedules(self):
        stub = StubCnn([cnn_payload(33.2, self.clock.now)])
        svc = self.svc(stub)
        env = svc.read()
        self.assertEqual(env["status"], "pending")
        self.assertEqual(stub.calls, 0)               # read path: no fetch
        self.assertEqual(svc.run_once()["status"], "ok")
        env = svc.read()
        self.assertEqual(env["status"], "fresh")
        self.assertEqual(env["data"]["score"], 33.2)
        self.assertIsNotNone(env["observedAt"])
        # Next poll scheduled one cadence out, single-flight.
        svc.schedule_next()
        self.assertEqual(svc.jobs.active_count(svc.job_key), 1)
        self.assertIsNone(svc.run_once())             # not due yet
        self.clock.advance(301)
        stub.outcomes.append(cnn_payload(34.0, self.clock.now))
        self.assertEqual(svc.run_once()["status"], "ok")
        self.assertEqual(svc.read()["data"]["score"], 34.0)

    def test_unchanged_observation_does_not_reset_freshness(self):
        stub = StubCnn([cnn_payload(33.2, self.clock.now)])
        svc = self.svc(stub)
        svc.read(); svc.run_once()
        fetched = svc.read()["fetchedAt"]
        self.clock.advance(301)                        # stale, poll due
        stub.outcomes.append(cnn_payload(33.2, self.clock.now - 301))
        self.assertEqual(svc.read()["status"], "stale")  # last-good served
        self.assertEqual(svc.run_once()["status"], "unchanged")
        env = svc.read()
        self.assertEqual(env["status"], "stale")       # not relabelled fresh
        self.assertEqual(env["fetchedAt"], fetched)

    def test_429_cooldown_and_schema_drift_keep_last_good(self):
        stub = StubCnn([cnn_payload(33.2, self.clock.now)])
        svc = self.svc(stub)
        svc.read(); svc.run_once()
        self.clock.advance(301)
        stub.outcomes.append(RateLimited(retry_after=3600))
        svc.read()
        res = svc.run_once()
        self.assertEqual(res["status"], "rate_limited")
        self.assertGreaterEqual(res["cooldownUntil"], self.clock.now + 3600)
        calls = stub.calls
        svc.read()                                     # admits, gate blocks
        self.assertEqual(svc.run_once()["status"], "gate_blocked")
        self.assertEqual(stub.calls, calls)            # zero calls in cooldown
        self.assertEqual(svc.read()["data"]["score"], 33.2)  # last-good
        self.clock.advance(3601)
        stub.outcomes.append({"score": "banana", "timestamp": None})
        svc.read()
        self.assertEqual(svc.run_once()["status"], "error")
        self.assertEqual(svc.read()["data"]["score"], 33.2)  # still last-good

    def test_hard_ttl_expires_and_kill_switch(self):
        stub = StubCnn([cnn_payload(33.2, self.clock.now)])
        svc = self.svc(stub)
        svc.read(); svc.run_once()
        self.clock.advance(25 * 3600)
        env = svc.read()
        self.assertEqual(env["status"], "pending")     # not served as current
        self.assertIsNone(env["data"])
        os.environ["SCREENER_CNN_DISABLED"] = "1"
        try:
            self.assertEqual(svc.read()["status"], "unavailable")
            self.assertEqual(svc.run_once()["status"], "disabled")
        finally:
            os.environ.pop("SCREENER_CNN_DISABLED", None)


if __name__ == "__main__":
    unittest.main()
