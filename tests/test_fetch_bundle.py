import csv, json, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from screener import sentiment_fetch as S


def _ms(y, m, d, hh=0):
    return int(datetime(y, m, d, hh, tzinfo=timezone.utc).timestamp() * 1000)


RAW = {
    "fear_and_greed": {"score": 22.09, "rating": "extreme fear",
                       "timestamp": "2026-12-15T23:55:38+00:00",
                       "previous_close": 23.94},
    "fear_and_greed_historical": {"score": 22.09, "rating": "extreme fear",
        "data": [{"x": _ms(2026, 12, 14), "y": 23.94, "rating": "extreme fear"},
                 {"x": _ms(2026, 12, 15), "y": 22.09, "rating": "extreme fear"},
                 # duplicate midnight same date: keep last
                 {"x": _ms(2026, 12, 15), "y": 22.50, "rating": "extreme fear"},
                 # intraday point: history only, NY date
                 {"x": _ms(2026, 12, 15, 16), "y": 21.0, "rating": "extreme fear"}]},
    "put_call_options": {"score": 12.6, "rating": "extreme fear",
        "data": [{"x": _ms(2026, 12, 15), "y": 0.865}]},
}


class FakeResp:
    def __init__(self, content, url):
        self.content, self.url = content, url
    def raise_for_status(self):
        pass
    def json(self):
        return json.loads(self.content)


class FakeSession:
    """CNN + FRED per-series; SP500 fails (non-fatal path)."""
    def get(self, url, timeout=None, params=None, headers=None):
        if "cnn" in url or "dataviz" in url:
            assert "Mozilla/5.0 (X11" in headers["User-Agent"]  # full UA
            return FakeResp(json.dumps(RAW).encode(), url)
        sid = params["id"]
        if sid == "SP500":
            raise RuntimeError("boom")
        base = {"VIXCLS": 25.0, "BAMLH0A0HYM2": 4.0, "BAMLC0A0CM": 1.0}[sid]
        rows = ["observation_date," + sid] + [
            f"2026-{(i % 12) + 1:02d}-{(i % 27) + 1:02d},{base + i * 0.001}"
            for i in range(80)]
        # unique sorted dates: rebuild properly
        import datetime as dt
        rows = ["observation_date," + sid] + [
            f"{(dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat()},"
            f"{base + i * 0.001}" for i in range(80)]
        return FakeResp(("\n".join(rows) + "\n").encode(),
                        url + "?id=" + sid)


class TestFetchBundle(unittest.TestCase):
    def test_parse_cnn_daily_midnight_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            out = S.parse_cnn(RAW, td, "2026-12-16T00:00:00+00:00")
            self.assertEqual(out["historyPoints"], 5)
            daily = list(csv.DictReader(open(Path(td) / "cnn_daily_long.csv")))
            comp = [r for r in daily
                    if r["series"] == "fear_and_greed_historical"]
            self.assertEqual([(r["date"], r["value"]) for r in comp],
                             [("2026-12-14", "23.94"),
                              ("2026-12-15", "22.5")])  # keep last
            cur = list(csv.DictReader(open(Path(td) / "cnn_current.csv")))
            self.assertEqual({r["series"] for r in cur},
                             {"fear_and_greed", "fear_and_greed_historical",
                              "put_call_options"})
            with self.assertRaises(ValueError):
                S.parse_cnn({"x": {"data": [{"x": _ms(2026, 1, 1, 5),
                                              "y": 1}]}}, td, "t")

    def test_parse_fred_series(self):
        pts = S.parse_fred_series_csv(
            "observation_date,SP500\n2026-12-14,6893.46\n2026-12-15,.\n",
            "SP500")
        self.assertEqual(pts, [("2026-12-14", 6893.46)])
        with self.assertRaises(ValueError):
            S.parse_fred_series_csv(
                "observation_date,SP500\n2026-12-14,1\n2026-12-14,2\n",
                "SP500")
        with self.assertRaises(ValueError):
            S.parse_fred_series_csv("observation_date,SP500\n2026-12-14,.\n",
                                    "SP500")

    def test_bundle_manifest_and_caches(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            etf = {s: {"dates": ["2026-12-14", "2026-12-15"],
                       "close": [100.0, 101.0]}
                   for s in ("SPY", "IEF", "HYG", "TLT")}
            with mock.patch.object(S, "CACHE", td / "fear_greed.json"), \
                 mock.patch.object(S, "FRED_CACHE", td / "fred_oas.json"):
                b = S.create_input_bundle(
                    out_dir=td / "bundles" / "b1", session=FakeSession(),
                    etf_bars=etf,
                    now=datetime(2026, 12, 16, tzinfo=timezone.utc))
                self.assertTrue((td / "fear_greed.json").exists())
                self.assertTrue((td / "fred_oas.json").exists())
            d = Path(b["bundleDir"])
            for name in ("cnn_snapshot.json", "cnn_current.csv",
                         "cnn_history_long.csv", "cnn_daily_long.csv",
                         "VIXCLS.csv", "BAMLH0A0HYM2.csv", "BAMLC0A0CM.csv",
                         "SPY.csv", "market_inputs.csv", "manifest.json"):
                self.assertTrue((d / name).exists(), name)
            m = json.loads((d / "manifest.json").read_text())
            self.assertIn("SP500", m["errors"])  # non-fatal recorded
            self.assertIn("CNN", m["sources"])
            self.assertEqual(b["cnn"]["score"], 22.09)
            self.assertEqual(
                b["cnn"]["components"]["put_call_options"]["score"], 12.6)
            self.assertEqual(len(b["fred"]["points"]), 80)
            self.assertAlmostEqual(b["fred"]["points"][0]["spread"], 3.0)
            mi = list(csv.DictReader(open(d / "market_inputs.csv")))
            self.assertIn("HY_IG_SPREAD", mi[0])
            self.assertFalse(list((td / "bundles").glob(".tmp-*")))

    def test_bundle_failure_falls_back_to_cache(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "fear_greed.json").write_text(json.dumps(
                {"score": 22.09, "isCnn": True}))
            (td / "fred_oas.json").write_text(json.dumps(
                {"points": [{"date": "2026-12-14", "spread": 3.0}]}))
            with mock.patch.object(S, "CACHE", td / "fear_greed.json"), \
                 mock.patch.object(S, "FRED_CACHE", td / "fred_oas.json"), \
                 mock.patch.object(S, "create_input_bundle",
                                   side_effect=RuntimeError("net down")):
                inp = S.fetch_sentiment_inputs(offline=False)
            self.assertEqual(inp["cnn"]["score"], 22.09)
            self.assertIn("net down", inp["cnn"]["staleCacheError"])
            self.assertEqual(inp["fred"]["points"][0]["spread"], 3.0)
            self.assertEqual(inp["bundle"]["fallback"], "cache")


if __name__ == "__main__":
    unittest.main()
