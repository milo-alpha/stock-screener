"""Regression tests for the 2026-12-29 engine peer-review fixes.

One class per claim: provider_gate 429 reclaim/cap, vendor_cache
negative-over-ok, yahoo_holders fencing/heartbeat/order, 13F
amendment replace consistency, events corrupt-store quarantine +
atomic write, patterns mid-bar invalidation + neck guards, scan
per-symbol guard, bars-gate corrupt fail-closed, dynamic CUSIP
quarter keys, release-id path format, urllib3 declaration.
"""
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import pandas as pd

from screener import ownership as OWN
from screener import scan as SCAN
from screener.api_v1 import ApiV1
from screener.data import YahooBarsGate, YahooCooldown
from screener.edgar_archive import EdgarArchive, _epoch
from screener.events import upsert_events
from screener.patterns import breakout_state
from screener.patterns.reversal import _double, _head_shoulders, \
    _triple_multiple
from screener.providers.yahoo_holders import HoldersService, job_key
from screener.sec13f_bulk import _agg_side, load_mapping_cusips
from screener.storage import connect, JobStore, ProviderGate, VendorCache
from screener.storage.clock import FakeClock
from screener.storage.provider_gate import COOLDOWN_CAP, Cooldown
from screener.storage.releases import (ReleaseStore,
                                       ReleaseValidationError,
                                       valid_release_id)

PAYLOAD = {"reportDate": "2026-09-30", "institutionsCount": 7809,
           "topInstitutions": []}


class GateTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.conn = connect(":memory:")
        self.gate = ProviderGate(self.conn, self.clock)

    def test_record_429_after_slot_reclaimed_still_cools_down(self):
        t1 = self.gate.acquire("yahoo")
        self.clock.advance(61)  # lease (60s) + spacing elapsed
        t2 = self.gate.acquire("yahoo")  # slot reclaimed
        until = self.gate.record_429("yahoo", t1)  # stale token
        state = self.gate.state("yahoo")
        # Cooldown recorded (was a silent 0-row no-op) ...
        self.assertEqual(state["cooldown_until"], until)
        self.assertGreater(until, self.clock())
        self.assertEqual(state["cooldown_level"], 1)
        # ... without clearing the new owner's slot.
        self.assertEqual(state["inflight_token"], t2)
        with self.assertRaises(Cooldown):
            self.gate.acquire("yahoo")

    def test_retry_after_capped_at_6h(self):
        token = self.gate.acquire("yahoo")
        until = self.gate.record_429("yahoo", token,
                                     retry_after=10 ** 9)
        self.assertEqual(until - self.clock(), COOLDOWN_CAP)

    def test_heartbeat_fenced(self):
        token = self.gate.acquire("yahoo")
        self.assertTrue(self.gate.heartbeat("yahoo", token))
        self.assertFalse(self.gate.heartbeat("yahoo", "wrong"))


class VendorCacheTest(unittest.TestCase):
    def test_put_negative_never_overwrites_unexpired_ok(self):
        clock = FakeClock()
        cache = VendorCache(connect(":memory:"), clock)
        cache.put_ok("yahoo", "holders", "AAPL", PAYLOAD,
                     report_date="2026-09-30")
        stored = cache.put_negative("yahoo", "holders", "AAPL",
                                    "confirmed_empty")
        self.assertFalse(stored)
        env = cache.get("yahoo", "holders", "AAPL")
        self.assertEqual(env["status"], "fresh")
        self.assertEqual(env["data"], PAYLOAD)
        # Past hard TTL the negative may replace the expired row.
        clock.advance(31 * 86400)
        self.assertTrue(cache.put_negative(
            "yahoo", "holders", "AAPL", "unsupported"))
        self.assertEqual(cache.get("yahoo", "holders", "AAPL")
                         ["status"], "negative")


class HoldersFencingTest(unittest.TestCase):
    def test_lease_lost_worker_writes_no_cache_and_does_not_crash(self):
        clock = FakeClock()
        conn = connect(":memory:")

        class StealingTransport:
            def fetch_holders(self, symbol):
                clock.advance(61)  # outlive job + gate leases
                # Another worker reclaims the job.
                JobStore(conn, clock).claim(kind="yahoo_holders")
                return dict(PAYLOAD)

        svc = HoldersService(conn, clock, StealingTransport(),
                             heartbeat_interval=None)
        svc.jobs.enqueue(job_key("AAPL"), "yahoo_holders",
                         {"symbol": "AAPL"})
        res = svc.run_once()
        self.assertEqual(res["status"], "stale_lease")
        self.assertEqual(svc.cache.get("yahoo", "holders", "AAPL")
                         ["status"], "miss")

    def test_heartbeat_extends_lease_during_slow_fetch(self):
        clock = FakeClock()
        with TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.db")

            class SlowTransport:
                def fetch_holders(self, symbol):
                    clock.advance(30)
                    time.sleep(0.25)  # heartbeat fires (0.05s)
                    clock.advance(40)  # 70s > original 60s lease
                    return dict(PAYLOAD)

            svc = HoldersService(conn, clock, SlowTransport(),
                                 heartbeat_interval=0.05)
            svc.jobs.enqueue(job_key("AAPL"), "yahoo_holders",
                             {"symbol": "AAPL"})
            res = svc.run_once()
            self.assertEqual(res["status"], "ok")
            self.assertEqual(svc.read("AAPL")["status"], "fresh")
            # Gate released (last) and job done.
            self.assertIsNone(svc.gate.state("yahoo")
                              ["inflight_token"])
            conn.close()


class AmendmentReplaceTest(unittest.TestCase):
    """Ownership + bulk aggregate must match archive replace."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "t.db")
        self.cutoff = _epoch("2026-11-30")
        self.period = "2026-09-30"
        self.clock = lambda: self.cutoff
        c = self.conn
        c.execute("INSERT INTO securities VALUES "
                  "(1,'SEC000001','Acme',111,0,0)")
        c.execute("INSERT INTO security_identifiers VALUES "
                  "('SEC000001','ticker','ACME',0,NULL)")
        c.execute("INSERT INTO security_identifiers VALUES "
                  "('SEC000001','cusip','123456789',0,NULL)")
        c.execute(
            "INSERT INTO holdings_13f_cusip_agg VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.period, "2026-06-30", self.cutoff, "123456789",
             None, 1, 0, 1, 0, 0, 2, 0, 0, 0, 0, 1, 0, self.cutoff))
        # Mgr1: base 600, supplement REPLACES with 250.
        # Mgr2: base 400, supplement zero-share REMOVES.
        filings = [("b1", 1, "13F-HR", None, "2026-11-01"),
                   ("s1", 1, "13F-HR/A", "adds_new_holdings",
                    "2026-11-15"),
                   ("b2", 2, "13F-HR", None, "2026-11-01"),
                   ("s2", 2, "13F-HR/A", "adds_new_holdings",
                    "2026-11-15")]
        for acc, cik, form, atype, filed in filings:
            c.execute(
                "INSERT INTO edgar_filings(accession,form,filer_cik,"
                "period_of_report,filed_at,parse_status,"
                "amendment_type,created_at,updated_at) VALUES "
                "(?,?,?,?,?,'parsed',?,0,0)",
                (acc, form, cik, self.period, _epoch(filed), atype))
        for acc, cik in (("p1", 1), ("p2", 2)):
            c.execute(
                "INSERT INTO edgar_filings(accession,form,filer_cik,"
                "period_of_report,filed_at,parse_status,"
                "amendment_type,created_at,updated_at) VALUES "
                "(?,'13F-HR',?,'2026-06-30',?,'parsed',NULL,0,0)",
                (acc, cik, _epoch("2026-08-01")))
            c.execute(
                "INSERT INTO holdings_13f VALUES "
                "(?,?,'2026-06-30','123456789',NULL,'ACME','COM',"
                "NULL,500,'SH',NULL,'SOLE',NULL,NULL,NULL)",
                (acc, cik))
        for acc, cik, shares in (("b1", 1, 600), ("s1", 1, 250),
                                 ("b2", 2, 400), ("s2", 2, 0)):
            c.execute(
                "INSERT INTO holdings_13f VALUES "
                "(?,?,?,'123456789',NULL,'ACME','COM',NULL,?,'SH',"
                "NULL,'SOLE',NULL,NULL,NULL)",
                (acc, cik, self.period, shares))
        c.execute(
            "INSERT INTO xbrl_facts VALUES (111,'us-gaap',"
            "'CommonStockSharesOutstanding','shares','',?,2000,"
            "'a1','10-Q','Q3',2026,?,NULL)",
            (self.period, _epoch("2026-11-01")))
        self.universe = [{"symbol": "ACME",
                          "securityId": "SEC000001",
                          "issuerCik": 111, "name": "Acme"}]

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_replace_not_sum_everywhere(self):
        archive = EdgarArchive(self.conn, self.clock,
                               raw_dir=self.tmp.name)
        view = archive.holdings_13f_view(
            self.period, cutoff=self.cutoff, cusip="123456789")
        self.assertEqual(view["data"]["managerCount"], 1)
        self.assertEqual(view["data"]["reportedSharesSum"], 250)

        eff, _, _ = archive.effective_accessions(self.period,
                                                 self.cutoff)
        agg = _agg_side(self.conn, eff, self.period, set(eff))
        self.assertEqual(agg["123456789"][0], 1)  # manager count

        out = OWN.materialize_ownership(
            self.conn, self.clock, universe=self.universe)
        self.assertEqual(out["status"], "ok")
        result = OWN.read_ownership(self.conn, "ACME")["result"]
        # 250/2000, not (600+250+400)/2000 summed, mgr2 removed.
        self.assertAlmostEqual(result["institutionalPct"], 0.125)
        self.assertEqual(
            len(result["concentration"]["topHolders"]), 1)


class EventsTest(unittest.TestCase):
    def test_corrupt_store_quarantined_not_wiped(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.json"
            path.write_text("{corrupt history")
            res = upsert_events([], {}, "2026-12-29", path=path)
            quarantined = res["quarantinedCorruptStore"]
            self.assertIsNotNone(quarantined)
            self.assertEqual(Path(quarantined).read_text(),
                             "{corrupt history")
            # Fresh store written atomically, no tmp left behind.
            self.assertEqual(json.loads(path.read_text())
                             ["events"], [])
            self.assertEqual(list(Path(tmp).glob("*.tmp-*")), [])


class PatternsGuardTest(unittest.TestCase):
    def _df(self, closes, volumes=None):
        n = len(closes)
        return pd.DataFrame({
            "open": closes, "high": closes, "low": closes,
            "close": closes,
            "volume": volumes or [1000] * n})

    def test_mid_bar_invalidation_kills_volume_breakout(self):
        closes = [100.0] * 60 + [110.0, 90.0, 112.0]
        vols = [1000] * 60 + [5000, 1000, 1000]  # trigger confirms
        setup = {"pivot": 105.0, "invalidation": 95.0,
                 "pivot_confirm_idx": 59}
        out = breakout_state(self._df(closes, vols), setup)
        self.assertEqual(out["state"], "invalidated")
        # Control: no mid-bar invalidation -> confirmed.
        closes2 = [100.0] * 60 + [110.0, 111.0, 112.0]
        out2 = breakout_state(self._df(closes2, vols), setup)
        self.assertEqual(out2["state"], "confirmed")

    def test_zero_neck_guards(self):
        df = self._df([100.0] * 80)
        # neck = 0 (double bottom L H L)
        pivots = [(10, "L", 50.0, 12), (25, "H", 0.0, 27),
                  (40, "L", 50.0, 42)]
        self.assertIsNone(_double(df, pivots, True))
        # extrapolated neckline <= 0 (H&S, steep down slope)
        pivots = [(0, "H", 100.0, 2), (10, "L", 90.0, 12),
                  (20, "H", 120.0, 22), (30, "L", 10.0, 32),
                  (45, "H", 100.0, 47)]
        self.assertIsNone(_head_shoulders(df, pivots, False))
        # zero extreme (triple bottom)
        pivots = [(0, "L", 0.0, 2), (10, "H", 50.0, 12),
                  (20, "L", 0.0, 22), (30, "H", 50.0, 32),
                  (45, "L", 0.0, 47)]
        self.assertIsNone(_triple_multiple(df, pivots, True))


class ScanGuardTest(unittest.TestCase):
    def test_one_bad_symbol_does_not_kill_scan(self):
        bars = {"dates": ["2026-12-29"], "open": [10.0],
                "high": [10.0], "low": [10.0], "close": [10.0],
                "volume": [1000]}
        snap = {"constituents": [
            {"symbol": "BAD", "name": "Bad", "sector": "Tech",
             "indices": ["SPX"]},
            {"symbol": "GOOD", "name": "Good", "sector": "Tech",
             "indices": ["SPX"]}],
            "sources": {"SPX": {"snapshotDate": "2026-12-29",
                                 "retrievedAt": "2026-12-29"}}}
        real_eval = SCAN.P.evaluate_pattern
        calls = {"n": 0}

        def flaky(df, trend_ok, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("detector boom")
            return real_eval(df, trend_ok, **kw)

        with mock.patch.object(SCAN.D, "fetch_universe",
                               return_value=snap), \
             mock.patch.object(SCAN.D, "fetch_all_bars",
                               return_value={"BAD": bars,
                                             "GOOD": bars,
                                             "^GSPC": bars}), \
             mock.patch.object(SCAN.D, "fetch_ticker_cik",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_eps",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_all_8k",
                               return_value={}), \
             mock.patch.object(SCAN.D, "fetch_bars",
                               return_value=bars), \
             mock.patch.object(SCAN.P, "evaluate_pattern", flaky), \
             mock.patch.object(SCAN.SENT_FETCH,
                               "fetch_sentiment_inputs",
                               return_value={"cnn": None,
                                             "fred": None,
                                             "bundle": None}), \
             mock.patch.object(SCAN.EV, "upsert_events",
                               return_value={}):
            report = SCAN.run_scan(offline=True)
        rows = {r["symbol"]: r for r in report["results"]}
        self.assertEqual(set(rows), {"BAD", "GOOD"})
        self.assertIn("detector boom", rows["BAD"]["scanError"])
        self.assertEqual(rows["BAD"]["pat"]["state"], "error")
        self.assertTrue(all(v == "unknown" for v in
                            rows["BAD"]["can_slim"]["rules"]
                            .values()))
        self.assertNotIn("scanError", rows["GOOD"])


class BarsGateCorruptTest(unittest.TestCase):
    def test_corrupt_gate_file_fails_closed(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "yahoo_bars_gate.json"
            path.write_text("{not json")
            gate = YahooBarsGate(state_path=path,
                                 clock=lambda: 1000.0)
            with self.assertRaises(YahooCooldown):
                gate.acquire()
            self.assertEqual(gate.state()["cooldownUntil"], 1600.0)
            # Corrupt evidence left in place, not overwritten.
            self.assertEqual(path.read_text(), "{not json")


class CusipMappingTest(unittest.TestCase):
    def test_dynamic_quarter_keys(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.json"
            path.write_text(json.dumps({"tickers": {"ACME": {
                "cusip2027Q1": "111111111",
                "cusip2026Q4": "222222222",
                "cusip2026Q2": "333333333",
                "figi": "BBG000000001"}}}))
            cusips, per_ticker = load_mapping_cusips(path)
            self.assertEqual(cusips, {"111111111", "222222222",
                                      "333333333"})
            # Chronological order, future quarters included.
            self.assertEqual(per_ticker["ACME"]["cusips"],
                             ["333333333", "222222222", "111111111"])


class ReleaseIdTest(unittest.TestCase):
    def test_format_and_traversal_rejected(self):
        self.assertTrue(valid_release_id("20261221T042403Z-211cda704c7a"))
        self.assertTrue(valid_release_id(
            "20261221T042403Z-211cda704c7a-1234"))
        for bad in ("..", "../etc", "nope", "20261221-211cda704c7a",
                    "20261221T042403Z-XYZ", "", None):
            self.assertFalse(valid_release_id(bad), bad)
        conn = connect(":memory:")
        store = ReleaseStore(conn, FakeClock(), root="/tmp/nope")
        with self.assertRaises(ReleaseValidationError):
            store.manifest("../../etc")
        api = ApiV1(conn, FakeClock(), releases_root="/tmp/nope",
                    flag="shadow")
        for path in ("/v1/screener/releases/../../rows",
                     "/v1/screener/releases/nope/rows",
                     "/v1/screener/releases/"
                     "20261221T042403Z-211cda704c7a/extra/rows"):
            status, _, _ = api.handle("GET", path)
            self.assertEqual(status, 404, path)


class PackagingTest(unittest.TestCase):
    def test_urllib3_declared(self):
        text = (Path(__file__).resolve().parent.parent
                / "pyproject.toml").read_text()
        self.assertIn('"urllib3', text)


if __name__ == "__main__":
    unittest.main()
