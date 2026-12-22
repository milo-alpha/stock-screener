"""Phase 6-7: pinned features + API v1 flag/shadow/rollback."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from screener.api_v1 import ApiV1, make_wsgi
from screener.edgar_archive import EdgarArchive
from screener.features import (KEY_13F, KEY_FORM4, FeatureConfig,
                               PinnedFeatureEngine, aggregate_all)
from screener.storage import ReleaseStore, SecurityRegistry, connect
from screener.storage.clock import FakeClock


def epoch(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


def holding(cusip="037833100"):
    return {"cusip": cusip, "issuer_name": "APPLE INC",
            "title_of_class": "COM", "value_usd": 1000, "shares": 100,
            "share_type": "SH", "discretion": "SOLE"}


CFG = FeatureConfig(min_panel_managers=2)


class Phase67Base(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(epoch("2026-12-21"))
        self.conn = connect(":memory:")
        self.tmp = tempfile.mkdtemp()
        self.archive = EdgarArchive(self.conn, self.clock,
                                    raw_dir=Path(self.tmp) / "raw")
        self.registry = SecurityRegistry(self.conn, self.clock)
        ids = self.registry.sync(
            [{"symbol": "AAPL", "name": "Apple", "cusip": "037833100",
              "figi": "BBG000B9XRY4"},
             {"symbol": "MSFT", "name": "Microsoft",
              "cusip": "594918104"},
             {"symbol": "VYLR", "name": "No mapping"}],
            {"AAPL": {"cik": 320193}, "MSFT": {"cik": 789019},
             "VYLR": {"cik": 999999}})
        self.ids = ids
        self.engine = PinnedFeatureEngine(
            self.conn, self.clock, archive=self.archive, config=CFG)
        self.releases = ReleaseStore(self.conn, self.clock,
                                     root=Path(self.tmp) / "releases")

    def ingest13f(self, accession, manager, period, filed, rows,
                  form="13F-HR", amendment_type=None):
        return self.archive.ingest_filing(
            accession, form, filed, filer_cik=manager,
            period_of_report=period, rows=rows,
            amendment_type=amendment_type)

    def seed_13f(self):
        # Panel managers 1,2 both quarters; AAPL holders 1 -> 2 (+1),
        # MSFT holders 2 -> 1 (-1) within panel.
        self.ingest13f("P1", 1, "2026-06-30", "2026-08-10", [holding()])
        self.ingest13f("P2", 2, "2026-06-30", "2026-08-10",
                       [holding("594918104")])
        self.ingest13f("Q1", 1, "2026-09-30", "2026-11-10", [holding()])
        self.ingest13f("Q2", 2, "2026-09-30", "2026-11-10", [holding()])

    def rows(self):
        return [{"symbol": s, "securityId": self.ids[s], "close": 100.0,
                 "can_slim": {"rules": {"I": "unknown"},
                              "evidence": {"I": {"status": "unknown"}}}}
                for s in ("AAPL", "MSFT", "VYLR")]

    def publish(self, as_of="2026-12-18", close=100.0):
        rows = self.rows()
        for r in rows:
            r["close"] = close
        pinned = self.engine.pin(rows, cutoff=epoch("2026-12-21"))
        payload = {"asOf": as_of, "results": rows,
                   "indices": [{"key": "VIX", "close": 20.0}],
                   "movers": {"top": []},
                   "sentiment": {"vix": {"close": 20.0}},
                   "pinnedFeatures": {"summary": pinned["summary"]}}
        manifest = self.releases.publish(
            payload, inputs={"featureSetId": pinned["featureSetId"]})
        self.engine.bind_release(manifest["releaseId"],
                                 pinned["featureSetId"])
        return manifest, payload, pinned


class Phase6Test(Phase67Base):
    def test_13f_three_valued_and_mapping_unknown(self):
        self.seed_13f()
        per, summary = self.engine.compute(self.rows())
        aapl = per[self.ids["AAPL"]][KEY_13F]
        self.assertEqual((aapl["outcome"], aapl["value"]), ("pass", 1))
        self.assertEqual(aapl["canSlimI"], "unknown_non_blocking")
        msft = per[self.ids["MSFT"]][KEY_13F]
        self.assertEqual((msft["outcome"], msft["value"]), ("fail", -1))
        vylr = per[self.ids["VYLR"]][KEY_13F]
        self.assertEqual(vylr["outcome"], "unknown")
        self.assertEqual(vylr["reason"], "no_cusip_figi_mapping")
        self.assertEqual(summary["mapped13f"], 2)

    def test_panel_too_small_and_artifact_quarantine(self):
        self.seed_13f()
        strict = PinnedFeatureEngine(
            self.conn, self.clock, archive=self.archive,
            config=FeatureConfig(min_panel_managers=100))
        feat = strict.compute_one(self.ids["AAPL"])[KEY_13F]
        self.assertEqual(feat["reason"], "comparable_panel_too_small")
        # Artifact: 150 managers appear holding AAPL in Q3 only, all
        # also in panel via MSFT in Q2 -> delta = whole base.
        for m in range(10, 160):
            self.ingest13f(f"AP{m}", m, "2026-06-30", "2026-08-10",
                           [holding("594918104")])
            self.ingest13f(f"AQ{m}", m, "2026-09-30", "2026-11-10",
                           [holding()])
        feat = self.engine.compute_one(self.ids["AAPL"])[KEY_13F]
        self.assertEqual(feat["outcome"], "unknown")
        self.assertEqual(feat["reason"],
                         "possible_corporate_action_artifact")

    def test_form4_positive_passes_incomplete_absence_unknown(self):
        def txn(owner, code="P"):
            return {"issuer_cik": 320193, "issuer_ticker": "AAPL",
                    "owner_cik": owner, "owner_name": f"O{owner}",
                    "transaction_date": "2026-12-01", "code": code,
                    "shares": 10, "price": 100, "derivative": 0}
        # No filings, no watermark: unknown, not fail.
        feat = self.engine.compute_one(self.ids["AAPL"])[KEY_FORM4]
        self.assertEqual(feat["outcome"], "unknown")
        # One purchaser, incomplete coverage: still unknown.
        self.archive.ingest_filing("F1", "4", "2026-12-03",
                                   issuer_cik=320193, rows=[txn(1)])
        feat = self.engine.compute_one(self.ids["AAPL"])[KEY_FORM4]
        self.assertEqual(feat["outcome"], "unknown")
        self.assertEqual(feat["value"], 1)
        # Second distinct purchaser: positive evidence passes even
        # though discovery coverage is incomplete.
        self.archive.ingest_filing("F2", "4", "2026-12-04",
                                   issuer_cik=320193, rows=[txn(2)])
        feat = self.engine.compute_one(self.ids["AAPL"])[KEY_FORM4]
        self.assertEqual((feat["outcome"], feat["value"]), ("pass", 2))
        # Complete coverage + no buying (MSFT): fail.
        self.archive.set_watermark("form4", "all", "2026-12-21")
        feat = self.engine.compute_one(self.ids["MSFT"])[KEY_FORM4]
        self.assertEqual(feat["outcome"], "fail")

    def test_pin_immutable_idempotent_and_release_bound(self):
        self.seed_13f()
        manifest, payload, pinned = self.publish()
        rows = self.rows()
        again = self.engine.pin(rows, cutoff=epoch("2026-12-21"))
        self.assertEqual(again["featureSetId"], pinned["featureSetId"])
        bound = self.engine.for_release(manifest["releaseId"])
        self.assertEqual(bound["featureSetId"], pinned["featureSetId"])
        self.assertEqual(
            bound["features"][self.ids["AAPL"]][KEY_13F]["outcome"],
            "pass")
        # Later amendment changes latest view, not the pinned set.
        self.ingest13f("Q1A", 1, "2026-09-30", "2026-12-22",
                       [holding("594918104")], form="13F-HR/A",
                       amendment_type="restatement")
        self.clock.advance(2 * 86400)
        latest = self.engine.compute_one(self.ids["AAPL"])[KEY_13F]
        self.assertEqual(latest["value"], 0)
        bound = self.engine.for_release(manifest["releaseId"])
        self.assertEqual(
            bound["features"][self.ids["AAPL"]][KEY_13F]["value"], 1)
        # I v1 enforced (default, Karlos-directed 2026-12-22):
        # descriptive delta pass, I outcome fail (fixture panel far
        # below H1>=20 floor) drives the official I rule.
        row = payload["results"][0]
        self.assertEqual(row["can_slim"]["rules"]["I"], "fail")
        ev_i = row["can_slim"]["evidence"]["I"]
        self.assertEqual(ev_i["descriptiveFeature"]["outcome"], "pass")
        self.assertEqual(ev_i["pinnedFeature"]["outcome"], "fail")
        self.assertEqual(ev_i["shadowOutcome"], "fail")
        self.assertEqual(ev_i["mode"], "enforced")

    def test_aggregate_all_kleene(self):
        self.assertEqual(aggregate_all(["pass", "pass"]), "pass")
        self.assertEqual(aggregate_all(["pass", "unknown"]), "unknown")
        self.assertEqual(aggregate_all(["unknown", "fail"]), "fail")
        self.assertEqual(aggregate_all([]), "unknown")


class Phase7Test(Phase67Base):
    def api(self, flag="shadow"):
        return ApiV1(self.conn, self.clock,
                     releases_root=Path(self.tmp) / "releases",
                     raw_dir=Path(self.tmp) / "raw", flag=flag,
                     feature_config=CFG)

    def test_flag_off_503_health_ok(self):
        api = self.api(flag="off")
        status, _, body = api.handle("GET", "/v1/health")
        self.assertEqual((status, body["flag"]), (200, "off"))
        status, _, body = api.handle("GET", "/v1/screener/current")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "feature_disabled")

    def test_current_rows_market_details_envelopes(self):
        self.seed_13f()
        manifest, _, _ = self.publish()
        api = self.api()
        status, headers, body = api.handle("GET", "/v1/screener/current")
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Release-Id"], manifest["releaseId"])
        self.assertFalse(body["authoritative"])  # shadow
        self.assertEqual(body["section"]["status"], "fresh")
        rid = manifest["releaseId"]
        status, _, body = api.handle(
            "GET", f"/v1/screener/releases/{rid}/rows",
            {"symbol": ["AAPL"]})
        self.assertEqual(body["section"]["data"]["total"], 1)
        row = body["section"]["data"]["rows"][0]
        self.assertEqual(
            row["pinnedFeatures"]["features"][KEY_13F]["outcome"],
            "pass")
        status, _, _ = api.handle(
            "GET", "/v1/screener/releases/nope/rows")
        self.assertEqual(status, 404)
        status, _, body = api.handle("GET", "/v1/market")
        sections = body["sections"]
        self.assertEqual(sections["indices"]["status"], "stale")
        self.assertEqual(sections["volatility"]["data"]["vix"]
                         ["close"], 20.0)
        self.assertIn(sections["fearGreed"]["status"],
                      ("pending", "unavailable", "fresh", "stale"))
        status, _, body = api.handle(
            "GET", "/v1/securities/AAPL/details",
            {"include": ["13f,form4,fundamentals,holders"]})
        self.assertEqual(status, 200)
        self.assertEqual(body["security"]["securityId"], self.ids["AAPL"])
        self.assertEqual(body["sections"]["13f"]["data"]["feature"]
                         ["outcome"], "pass")
        self.assertEqual(body["sections"]["form4"]["status"],
                         "unavailable")  # absence, no watermark
        self.assertEqual(body["sections"]["fundamentals"]["status"],
                         "unavailable")
        self.assertIn(body["sections"]["holders"]["status"],
                      ("pending", "unavailable"))
        status, _, _ = api.handle("GET", "/v1/securities/ZZZZ/details")
        self.assertEqual(status, 404)
        status, _, body = api.handle(
            "GET", "/v1/securities/AAPL/details",
            {"include": ["bogus"]})
        self.assertEqual(status, 400)

    def test_no_release_honest_unavailable(self):
        api = self.api(flag="on")
        status, _, body = api.handle("GET", "/v1/screener/current")
        self.assertEqual(status, 404)
        self.assertEqual(body["section"]["status"], "unavailable")
        status, _, body = api.handle("GET", "/v1/market")
        self.assertEqual(body["sections"]["indices"]["status"],
                         "unavailable")
        self.assertTrue(body["authoritative"])

    def test_shadow_compare_and_rollback(self):
        self.seed_13f()
        first, payload, _ = self.publish(close=100.0)
        api = self.api()
        report = api.shadow_compare(payload)
        self.assertEqual(report["verdict"], "match")
        legacy = json.loads(json.dumps(payload))
        legacy["results"][0]["close"] = 101.0
        legacy["results"] = legacy["results"][:2]
        report = api.shadow_compare(legacy)
        self.assertEqual(report["verdict"], "diff")
        self.assertEqual(report["fieldDiffCounts"], {"close": 1})
        self.assertEqual(report["missingInLegacy"], ["VYLR"])
        self.assertEqual(api.last_shadow_report()["verdict"], "diff")
        second, _, _ = self.publish(as_of="2026-12-19", close=102.0)
        self.assertEqual(self.releases.current_id(),
                         second["releaseId"])
        manifest = api.rollback()
        self.assertEqual(manifest["releaseId"], first["releaseId"])
        self.assertEqual(self.releases.current_id(), first["releaseId"])
        status, _, body = api.handle("GET", "/v1/screener/current")
        self.assertEqual(body["section"]["releaseId"],
                         first["releaseId"])

    def test_wsgi_adapter(self):
        self.seed_13f()
        self.publish()
        app = make_wsgi(self.api(flag="on"))
        captured = {}
        body = b"".join(app(
            {"REQUEST_METHOD": "GET", "PATH_INFO": "/v1/health",
             "QUERY_STRING": ""},
            lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("200"))
        self.assertEqual(json.loads(body)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
