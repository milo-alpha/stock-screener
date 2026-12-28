import unittest

from screener import audit_pilot as AP


class AuditPilotTest(unittest.TestCase):
    def test_classify_index(self):
        text = ("Vanguard Mega Cap Growth Index Fund seeks to track "
                "the performance of a benchmark index.")
        disp, excerpt = AP.classify_prospectus(
            text, "VANGUARD MEGA CAP GROWTH INDEX FUND")
        self.assertEqual(disp, "supported_index")
        self.assertIn("track", excerpt)

    def test_classify_active(self):
        text = ("New Perspective Fund is actively managed; portfolio "
                "managers select securities worldwide.")
        disp, _ = AP.classify_prospectus(text, "New Perspective Fund")
        self.assertEqual(disp, "supported_active")

    def test_classify_mixed_earliest_wins(self):
        # Objective language precedes generic active risk text.
        text = ("Acme Fund seeks to track an index and is actively "
                "managed to outperform it.")
        disp, _ = AP.classify_prospectus(text, "Acme Fund")
        self.assertEqual(disp, "supported_index")

    def test_validate_labels(self):
        AP._validate_labels([{"blindId": "B01",
                              "comparability": "comparable",
                              "finding": "no_contradiction"}])
        with self.assertRaises(ValueError):
            AP._validate_labels([{"blindId": "B01",
                                  "comparability": "non_comparable",
                                  "finding": "no_contradiction"}])

    def test_kappa_perfect(self):
        out = AP._kappa([("a", "a"), ("b", "b")])
        self.assertEqual(out["rawAgreement"], 1.0)
        self.assertEqual(out["kappa"], 1.0)


if __name__ == "__main__":
    unittest.main()


class ProspectusBatch2Test(unittest.TestCase):
    def _conn(self, n_index=17, n_active=40):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE nport_series(series_id TEXT, "
            "registrant_cik INT, registrant_name TEXT, "
            "series_name TEXT, mandate_bucket TEXT);"
            "CREATE TABLE nport_holdings_agg(series_id TEXT, "
            "period_end TEXT, value_usd REAL);"
            "CREATE TABLE adviser_series_edges(series_id TEXT, "
            "ncen_is_index TEXT);")
        for i in range(n_index):
            sid = f"IDX{i:02d}"
            conn.execute("INSERT INTO nport_series VALUES "
                         "(?,?,?,?,?)", (sid, 1, "Reg Trust",
                                         f"Acme {i} Index Fund",
                                         "index_tracking"))
            conn.execute("INSERT INTO nport_holdings_agg VALUES "
                         "(?,?,?)", (sid, AP.OBS_PERIOD,
                                     1000 - i))
        for i in range(n_active):
            sid = f"ACT{i:02d}"
            conn.execute("INSERT INTO nport_series VALUES "
                         "(?,?,?,?,?)", (sid, 2, "Reg Trust",
                                         f"Beta {i} Growth Fund",
                                         "unclassified"))
            conn.execute("INSERT INTO nport_holdings_agg VALUES "
                         "(?,?,?)", (sid, AP.OBS_PERIOD,
                                     1000 - i))
        # ETF index series must stay excluded even if largest.
        conn.execute("INSERT INTO nport_series VALUES (?,?,?,?,?)",
                     ("ETF0", 3, "ETF Trust", "Gamma Index ETF",
                      "index_tracking"))
        conn.execute("INSERT INTO nport_holdings_agg VALUES (?,?,?)",
                     ("ETF0", AP.OBS_PERIOD, 99999))
        return conn

    def test_batch2_queue_pool_exhausted(self):
        selected, meta = AP.select_batch2_series(self._conn())
        self.assertEqual(len(selected), 40)
        self.assertEqual(meta["suspectedIndexEligiblePool"], 17)
        self.assertEqual(meta["suspectedIndexTaken"], 12)
        self.assertTrue(meta["suspectedIndexPoolExhausted"])
        self.assertEqual(meta["suspectedActiveTaken"], 28)
        self.assertEqual(selected[0][1], 6)   # rank after pilot
        self.assertEqual(selected[11][2][0], "IDX16")
        self.assertEqual(selected[12][1], 6)
        self.assertEqual(selected[-1][1], 33)
        self.assertNotIn("ETF0", [r[0] for _s, _r, r in selected])
        pilot = AP.select_pilot_series(self._conn())
        self.assertEqual([r[0] for _s, r in pilot[:5]],
                         [f"IDX{i:02d}" for i in range(5)])

    def test_no_anchor_no_classification(self):
        # Mandate language in document head, exact series never
        # named: must not borrow it (wrong-series guard).
        text = ("Other Fund seeks to track an index and is "
                "actively managed.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "Oakmark Fund")
        self.assertEqual(disp, "unclassified")
        self.assertFalse(check["exactSeriesAnchorFound"])
        self.assertTrue(check["wrongSeriesRisk"])

    def test_generic_drop_first_variant_not_anchor(self):
        # 'growth fund' alone must not anchor Franklin Growth Fund
        # onto another series' section.
        text = ("Loomis Sayles Growth Fund is actively managed. "
                "Franklin Growth Fund long-term growth objective.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "Franklin Growth Fund")
        self.assertEqual(disp, "unclassified")
        self.assertEqual(check["anchorVariant"],
                         "franklin growth fund")

    def test_competing_series_flagged(self):
        text = ("Acme Index Fund Fund Summary Investment "
                "Objective. Beta Growth Fund is actively managed "
                "and seeks to track an index.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "Acme Index Fund",
            other_series_names=["Beta Growth Fund"])
        self.assertEqual(disp, "supported_active")
        self.assertEqual(check["competingSeriesBeforeMandate"],
                         ["Beta Growth Fund"])
        self.assertTrue(check["wrongSeriesRisk"])

    def test_actively_manages_and_hyphen_variant(self):
        text = ("PGIM Quant Solutions Large-Cap Index Fund "
                "Investment Objective seeks to replicate the "
                "performance of an index.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "PGIM Quant Solutions Large-Cap Index Fund")
        self.assertEqual(disp, "supported_index")
        self.assertFalse(check["wrongSeriesRisk"])
        disp2, _ = AP.classify_prospectus(
            "Beta Fund adviser actively manages the portfolio.",
            "Beta Fund")
        self.assertEqual(disp2, "supported_active")


class ProspectusGuardTest(unittest.TestCase):
    def test_plural_does_not_anchor(self):
        text = ("Oakmark Bond Fund summary. Process underpins "
                "all of the Oakmark funds. The Adviser actively "
                "manages the portfolio.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "Oakmark Fund")
        self.assertEqual(disp, "unclassified")
        self.assertFalse(check["exactSeriesAnchorFound"])

    def test_historical_active_does_not_beat_objective_index(self):
        text = ("Calvert Global Water Fund Summary Prospectus "
                "Investment Objective The Fund's objective is to "
                "seek to track the performance of an index. "
                "Calvert Global Water Fund | Fund Summary "
                "Prior to April 11, 2016, the Fund employed an "
                "active management strategy.")
        disp, _e, check = AP.classify_prospectus_detailed(
            text, "Calvert Global Water Fund")
        self.assertEqual(disp, "supported_index")
        self.assertIn("track", check["mandatePhrase"])

    def test_generic_and_negated_hits_skipped(self):
        text = ("Beta Growth Fund Summary Prospectus Investment "
                "Objective long-term growth. Management Risk. "
                "Actively managed funds are subject to risk. "
                "An index fund is not actively managed.")
        disp, _e, _c = AP.classify_prospectus_detailed(
            text, "Beta Growth Fund")
        self.assertEqual(disp, "unclassified")

    def test_supplement_detection(self):
        self.assertTrue(AP._is_supplement(
            "Acme Fund Supplement dated March 6, 2026 to the "
            "Fund's Summary Prospectus", ["acme fund"]))
        self.assertFalse(AP._is_supplement(
            "Acme Fund Summary Prospectus January 28, 2026. "
            "Statutory Prospectus, as may be amended or "
            "supplemented, is incorporated.", ["acme fund"]))

    def test_inc_stripped_variant(self):
        variants = [v for v, _w in AP._name_variants(
            "SMALLCAP World Fund Inc")]
        self.assertIn("smallcap world fund", variants)


class HeadingAnchorTest(unittest.TestCase):
    def test_mention_only_is_not_heading(self):
        text = ("Target Maturity ETF Summary Prospectus "
                "Investment Objective seeks to track an index. "
                + "filler " * 400
                + "Vanguard Wellesley Income Fund will liquidate.")
        variants = [v for v, _w in AP._name_variants(
            "VANGUARD WELLESLEY INCOME FUND")]
        self.assertFalse(AP._has_heading_anchor(text, variants))

    def test_title_is_heading_and_symbols_stripped(self):
        text = AP._strip("<p>SUMMARY PROSPECTUS MFS \u00ae "
                         "Research Fund</p>")
        variants = [v for v, _w in AP._name_variants(
            "MFS Research Fund")]
        self.assertTrue(AP._has_heading_anchor(text, variants))


class CombinedProspectusTest(unittest.TestCase):
    def test_cover_list_anchor_does_not_borrow_other_series(self):
        text = (
            "Calvert Funds Calvert International Responsible "
            "Index Fund Calvert U.S. Mid-Cap Core Responsible "
            "Index Fund Prospectus February 1, 2026 "
            "Calvert International Responsible Index Fund | "
            "Fund Summary Investment Objective seek to track "
            "the Calvert International Responsible Index. "
            + "filler " * 300
            + "Calvert US Mid-Cap Core Responsible Index Fund | "
              "Fund Summary Investment Objective seek to track "
              "the Calvert US Mid-Cap Core Responsible Index.")
        disp, excerpt, check = AP.classify_prospectus_detailed(
            text, "Calvert U.S. Mid Cap Core Responsible Index Fund",
            other_series_names=[
                "Calvert International Responsible Index Fund"])
        self.assertEqual(disp, "supported_index")
        self.assertIn("Mid-Cap Core Responsible Index", excerpt)
        self.assertNotIn("International Responsible Index (",
                         excerpt.split("...")[-1])
        self.assertFalse(check["wrongSeriesRisk"])
