"""R1-R8 ownership next steps (diagnostic-only, I v1 untouched)."""
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from screener import ownership_r as OR
from screener.storage import connect

CLOCK = lambda: 1_800_000_000.0  # noqa: E731


class OwnershipRTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.conn = connect(str(self.tmp / "t.db"))

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_normalize_and_13dg_parse(self):
        self.assertEqual(
            OR.normalize_name("The Vanguard Group, Inc."),
            "VANGUARD GROUP")
        doc = ("NAME OF REPORTING PERSON\nBlackRock, Inc.\n"
               "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11) "
               "7.4%")
        out = OR.parse_13dg_document(doc)
        self.assertEqual(out["percentOfClass"], 7.4)
        self.assertEqual(out["parseStatus"], "parsed")
        self.assertEqual(
            OR.parse_13dg_document("nothing")["parseStatus"],
            "unknown")
        self.assertEqual(OR.parse_13dg_document(
            "<percentOfClass>5.1</percentOfClass>"
        )["percentOfClass"], 5.1)

    def test_crosswalk_exact_name_passive_evidence_only(self):
        conn = self.conn
        conn.execute("INSERT INTO manager_dimension VALUES "
                     "(111,'2026-09-30','Example Index Trust',"
                     "'t',NULL,0)")
        conn.execute("INSERT INTO manager_dimension VALUES "
                     "(222,'2026-09-30','Other Manager LLC',"
                     "'t',NULL,0)")
        conn.executemany(
            "INSERT INTO nport_series VALUES (?,?,?,?,?,?,0)",
            [("S1", 999, "Example Index Trust",
              "Example Index Fund", "index_tracking", "name"),
             ("S2", 999, "Example Index Trust",
              "Example Bond Fund", "unclassified", "name"),
             ("S3", 888, "Unrelated Trust",
              "Unrelated Index Fund", "index_tracking", "name")])
        conn.executemany(
            "INSERT INTO nport_series_assets VALUES "
            "(?,?,?,?,?,?,?,?,?,0)",
            [("S1", "2026-09-30", 999, "Example Index Trust",
              "Example Index Fund", 950.0, 950.0, "A1",
              "2026-11-01"),
             ("S2", "2026-09-30", 999, "Example Index Trust",
              "Example Bond Fund", 50.0, 50.0, "A1",
              "2026-11-01"),
             ("S3", "2026-09-30", 888, "Unrelated Trust",
              "Unrelated Index Fund", 100.0, 100.0, "A2",
              "2026-11-01")])
        conn.execute(
            "INSERT INTO edgar_filings(accession,form,"
            "period_of_report,filed_at,parse_status,created_at,"
            "updated_at) VALUES ('ACC1','13F-HR','2026-09-30',0,"
            "'parsed',0,0)")
        conn.execute(
            "INSERT INTO holdings_13f(accession,manager_cik,"
            "period_of_report,cusip,value_usd,shares,share_type) "
            "VALUES ('ACC1',111,'2026-09-30','037833100',1000,"
            "10,'SH')")
        out = OR.build_crosswalk(conn, CLOCK)
        self.assertEqual(out["tiers"]["exact_name"], 1)
        self.assertEqual(out["mandateEvidenceGenerated"], 1)
        ev = conn.execute(
            "SELECT manager_cik,passive_aum_share,coverage_ratio "
            "FROM own_nport_mandate_evidence").fetchall()
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0][0], 111)
        self.assertEqual(ev[0][1], 0.95)
        self.assertGreaterEqual(ev[0][2], 0.80)
        tier = conn.execute(
            "SELECT tier FROM series_manager_crosswalk WHERE "
            "registrant_cik=888").fetchone()[0]
        self.assertEqual(tier, "unmapped")

    def test_audit_frame_and_score(self):
        conn = self.conn
        conn.execute(
            "INSERT INTO ownership_runs VALUES ('own-x','v',"
            "'2026-09-30','2026-06-30',0,3,'{}','h',0)")
        rows = [
            ("AAA", {"status": "known", "qualityFinding":
                     {"materialConflict": True}, "changes":
                     {"conflictFlag": True},
                     "institutionalPct": 0.5}),
            ("BBB", {"status": "known", "qualityFinding":
                     {"materialConflict": False}, "changes":
                     {"conflictFlag": True},
                     "institutionalPct": 0.5}),
            ("CCC", {"status": "known", "qualityFinding":
                     {"materialConflict": False}, "changes":
                     {"conflictFlag": False},
                     "institutionalPct": 1.2}),
        ]
        conn.executemany(
            "INSERT INTO ownership_results VALUES "
            "('own-x',?,?,?,?)",
            [(f"SEC{i}", s, "known", json.dumps(p))
             for i, (s, p) in enumerate(rows)])
        out = OR.conflict_audit_frame(conn, CLOCK, sample_size=3)
        self.assertEqual(out["frame"]["material_conflict_v2"], 1)
        self.assertEqual(out["sampled"], 3)
        self.assertEqual(out["labelsReturned"], 0)
        score = OR.conflict_audit_score(
            conn, {"AAA": True, "BBB": False, "CCC": False})
        self.assertEqual(score["precision"], 1.0)
        self.assertEqual(score["recall"], 1.0)

    def test_def14a_dispositions_full_universe(self):
        self.conn.execute(
            "INSERT INTO def14a_observations VALUES "
            "(1,'ACC','2026-01-01',100,1.5,'[]','parsed',NULL,0)")
        universe = [{"symbol": "AAA", "issuerCik": 1},
                    {"symbol": "BBB", "issuerCik": 2},
                    {"symbol": "CCC", "issuerCik": None}]
        out = OR.def14a_dispositions(self.conn, universe)
        self.assertEqual(out["universe"], 3)
        self.assertEqual(out["counts"],
                         {"parsed": 1,
                          "not_attempted": 1,
                          "no_issuer_cik": 1})

    def test_zip_archive_trim_recoverable(self):
        root = self.tmp
        (root / "data" / "downloads").mkdir(parents=True)
        zpath = root / "data" / "downloads" / "x.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("a.txt", "hello")
        dry = OR.zip_archive_trim(self.conn, CLOCK, root=root,
                                  dry_run=True)
        self.assertEqual(dry["actions"][0]["would"],
                         "archive_then_trim")
        self.assertTrue(zpath.exists())
        out = OR.zip_archive_trim(self.conn, CLOCK, root=root,
                                  dry_run=False)
        self.assertGreater(out["bytesReclaimed"], 0)
        self.assertFalse(zpath.exists())
        sha = out["actions"][0]["sha256"]
        archived = root / "data" / "edgar_raw" / sha[:2] / sha
        self.assertTrue(archived.exists())
        self.assertEqual(OR._sha256_file(archived), sha)

    def test_13dg_pilot_with_fake_fetcher(self):
        atom = b"""<?xml version="1.0"?><feed>
        <entry><title>SC 13G/A [Amend] - Statement</title>
        <link rel="alternate" type="text/html"
        href="https://www.sec.gov/Archives/edgar/data/320193/000119312524036431/0001193125-24-036431-index.htm"/>
        <updated>2024-02-01T00:00:00-05:00</updated></entry></feed>"""
        index = json.dumps({"directory": {"item": [
            {"name": "doc.htm"}]}}).encode()
        doc = (b"NAME OF REPORTING PERSON\nBig Fund LP\nPERCENT OF "
               b"CLASS REPRESENTED BY AMOUNT IN ROW (11) 6.2%")

        def fetcher(url):
            if "browse-edgar" in url:
                return atom if "13G" in url else b"<feed></feed>"
            if url.endswith("index.json"):
                return index
            return doc

        out = OR.schedule13dg_pilot(
            self.conn, CLOCK,
            [{"symbol": "AAPL", "issuerCik": 320193}],
            fetcher=fetcher, cache_dir=self.tmp / "c")
        self.assertEqual(out["issuers"], 1)
        block = OR.schedule13dg_block(self.conn, 320193)
        self.assertEqual(block["filings"][0]["percentOfClass"], 6.2)

    def test_baseline_manifest_shape(self):
        out = OR.baseline_manifest(self.conn, root=self.tmp)
        self.assertEqual(out["version"], "ownership_baseline.v1")
        self.assertEqual(len(out["manifestHash"]), 64)


if __name__ == "__main__":
    unittest.main()
