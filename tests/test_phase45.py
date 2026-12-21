"""Phase 4-5: EDGAR archive/ledger/views + XBRL fundamentals."""
import unittest
from datetime import datetime, timezone

from screener.edgar_archive import ArchiveCorrupt, EdgarArchive, RawArchive
from screener.fundamentals_xbrl import FundamentalsStore
from screener.storage import connect
from screener.storage.clock import FakeClock


def epoch(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


INFO = """<?xml version="1.0"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
 <infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>COM</titleOfClass>
 <cusip>037833100</cusip><figi>BBG000B9XRY4</figi><value>1000</value>
 <shrsOrPrnAmt><sshPrnamt>5000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
 <investmentDiscretion>SOLE</investmentDiscretion>
 <votingAuthority><Sole>5000</Sole><Shared>0</Shared><None>0</None></votingAuthority>
 </infoTable></informationTable>"""

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
 <periodOfReport>2026-12-01</periodOfReport>
 <issuer><issuerCik>320193</issuerCik><issuerTradingSymbol>AAPL</issuerTradingSymbol></issuer>
 <reportingOwner><reportingOwnerId><rptOwnerCik>111</rptOwnerCik>
 <rptOwnerName>DOE JOHN</rptOwnerName></reportingOwnerId></reportingOwner>
 <nonDerivativeTable><nonDerivativeTransaction>
  <securityTitle><value>Common Stock</value></securityTitle>
  <transactionDate><value>2026-12-01</value></transactionDate>
  <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
  <transactionAmounts><transactionShares><value>100</value></transactionShares>
  <transactionPricePerShare><value>200</value></transactionPricePerShare>
  <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
  </transactionAmounts>
  <postTransactionAmounts><sharesOwnedFollowingTransaction><value>1100</value>
  </sharesOwnedFollowingTransaction></postTransactionAmounts>
  <ownershipNature><directOrIndirectOwnership><value>D</value>
  </directOrIndirectOwnership></ownershipNature>
  <footnoteId id="F1"/>
 </nonDerivativeTransaction></nonDerivativeTable>
 <footnotes><footnote id="F1">Pursuant to a Rule 10b5-1 plan.</footnote></footnotes>
</ownershipDocument>"""


def holding(cusip="037833100", shares=100):
    return {"cusip": cusip, "issuer_name": "APPLE INC",
            "title_of_class": "COM", "value_usd": 1000, "shares": shares,
            "share_type": "SH", "discretion": "SOLE"}


class Phase4Test(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(epoch("2026-12-21"))
        self.conn = connect(":memory:")
        import tempfile
        self.archive = EdgarArchive(self.conn, self.clock,
                                    raw_dir=tempfile.mkdtemp())

    def ingest13f(self, accession, manager, period, filed, rows,
                  form="13F-HR", amendment_type=None):
        return self.archive.ingest_filing(
            accession, form, filed, filer_cik=manager,
            period_of_report=period, rows=rows,
            amendment_type=amendment_type)

    def test_raw_archive_dedupe_and_tamper(self):
        sha1 = self.archive.raw.put(b"hello")
        sha2 = self.archive.raw.put(b"hello")
        self.assertEqual(sha1, sha2)
        self.assertEqual(self.archive.raw.get(sha1), b"hello")
        self.archive.raw.path_for(sha1).write_bytes(b"evil")
        with self.assertRaises(ArchiveCorrupt):
            self.archive.raw.get(sha1)
        self.assertFalse(self.archive.raw.verify(sha1))

    def test_ledger_idempotent_and_revision(self):
        r1 = self.archive.ingest_filing("A1", "13F-HR", "2026-11-10",
                                        raw=INFO.encode(), filer_cik=1,
                                        period_of_report="2026-09-30")
        self.assertEqual((r1["status"], r1["rows"]), ("parsed", 1))
        r2 = self.archive.ingest_filing("A1", "13F-HR", "2026-11-10",
                                        raw=INFO.encode(), filer_cik=1,
                                        period_of_report="2026-09-30")
        self.assertEqual(r2["status"], "duplicate")
        changed = INFO.replace("5000", "6000").encode()
        r3 = self.archive.ingest_filing("A1", "13F-HR", "2026-11-10",
                                        raw=changed, filer_cik=1,
                                        period_of_report="2026-09-30")
        self.assertEqual(r3["status"], "parsed")
        self.assertEqual(len(self.archive.filing("A1")["revisions"]), 2)
        view = self.archive.holdings_13f_view("2026-09-30",
                                              cusip="037833100")
        self.assertEqual(view["data"]["managerCount"], 1)
        self.assertEqual(view["data"]["reportedSharesSum"], 6000)

    def test_parse_failure_quarantined_not_raised(self):
        r = self.archive.ingest_filing("BAD", "13F-HR", "2026-11-10",
                                       raw=b"<not xml", filer_cik=1,
                                       period_of_report="2026-09-30")
        self.assertEqual(r["status"], "quarantined")
        self.assertIn("ParseError", r["error"])

    def test_amendment_semantics_and_point_in_time(self):
        # Manager 1: restatement removes AAPL. Manager 2: adds_new adds.
        # Manager 3: unknown amendment -> quarantined. Manager 4: plain.
        self.ingest13f("M1", 1, "2026-09-30", "2026-11-10", [holding()])
        self.ingest13f("M1A", 1, "2026-09-30", "2026-12-01",
                       [holding("594918104")], form="13F-HR/A",
                       amendment_type="restatement")
        self.ingest13f("M2", 2, "2026-09-30", "2026-11-10",
                       [holding("594918104")])
        self.ingest13f("M2A", 2, "2026-09-30", "2026-12-01", [holding()],
                       form="13F-HR/A", amendment_type="adds_new_holdings")
        self.ingest13f("M3", 3, "2026-09-30", "2026-11-10", [holding()])
        self.ingest13f("M3A", 3, "2026-09-30", "2026-12-01", [holding()],
                       form="13F-HR/A")  # unknown -> quarantine
        self.ingest13f("M4", 4, "2026-09-30", "2026-11-10", [holding()])
        # Before amendments were filed: 3 holders, none quarantined.
        early = self.archive.holdings_13f_view(
            "2026-09-30", cutoff=epoch("2026-11-15"), cusip="037833100")
        self.assertEqual(early["data"]["managerCount"], 3)
        self.assertEqual(early["data"]["managersQuarantined"], 0)
        # After: M1 restated away, M2 added, M3 quarantined, M4 holds.
        late = self.archive.holdings_13f_view(
            "2026-09-30", cutoff=epoch("2026-12-21"), cusip="037833100")
        self.assertEqual(late["data"]["managerCount"], 2)
        self.assertEqual(late["data"]["managersReported"], 3)
        self.assertEqual(late["data"]["managersQuarantined"], 1)

    def test_qoq_comparable_panel(self):
        for manager in (1, 2, 3):
            self.ingest13f(f"P{manager}", manager, "2026-06-30",
                           "2026-08-10", [holding()])
        self.ingest13f("Q1", 1, "2026-09-30", "2026-11-10", [holding()])
        self.ingest13f("Q2", 2, "2026-09-30", "2026-11-10",
                       [holding("594918104")])
        self.ingest13f("Q4", 4, "2026-09-30", "2026-11-10", [holding()])
        view = self.archive.holdings_13f_view(
            "2026-09-30", cusip="037833100", prior_period="2026-06-30")
        d = view["data"]
        self.assertEqual(d["managerCount"], 2)       # managers 1,4
        self.assertEqual(d["priorManagerCount"], 3)  # managers 1,2,3
        self.assertEqual(d["comparablePanelManagers"], 2)  # 1,2 both qtrs
        self.assertEqual(d["panelDelta"], -1)        # 2 -> 1 within panel

    def test_form4_parse_and_coverage_absence(self):
        # No filings, no watermark: absence is not evidence.
        view = self.archive.form4_view(320193)
        self.assertEqual(view["status"], "unavailable")
        self.assertEqual(view["reason"],
                         "coverage_incomplete_absence_not_evidence")
        self.archive.set_watermark("form4", "all", "2026-12-21")
        view = self.archive.form4_view(320193)
        self.assertEqual(view["status"], "fresh")
        self.assertEqual(view["data"]["purchases"]["count"], 0)
        r = self.archive.ingest_filing("F4A", "4", "2026-12-03",
                                       raw=FORM4.encode())
        self.assertEqual((r["status"], r["rows"]), ("parsed", 1))
        view = self.archive.form4_view(320193, window_days=90)
        self.assertEqual(view["data"]["purchases"]["shares"], 100)
        self.assertEqual(view["data"]["purchases"]["value"], 20000)
        self.assertEqual(view["data"]["plan10b5_1Count"], 1)
        # Point-in-time: before filing date the trade was not knowable.
        early = self.archive.form4_view(320193, cutoff=epoch("2026-12-02"))
        self.assertEqual(early["status"], "unavailable")


def fact(start, end, val, filed, form="10-Q", fp="Q1", fy=2026, accn=None):
    return {"start": start, "end": end, "val": val, "filed": filed,
            "form": form, "fp": fp, "fy": fy,
            "accn": accn or f"A-{end}-{filed}"}


def payload(concept_facts):
    return {"facts": {"us-gaap": {
        c: {"units": {u: fs}} for c, (u, fs) in concept_facts.items()}}}


class Phase5Test(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(epoch("2026-12-21"))
        self.conn = connect(":memory:")
        self.store = FundamentalsStore(self.conn, self.clock)

    def revenue_payload(self):
        # FY2026 quarters via YTD chain: Q1 100, 6m 210, 9m 330, FY 460
        # => standalone 100/110/120/130, TTM 460. Prior Q1 80 (YoY +25%
        # is on latest quarter 130 vs prior-year Q4 -- absent; check Q1
        # derivation only through TTM + provenance).
        rev = [
            fact("2025-01-01", "2025-03-31", 80, "2025-05-01"),
            fact("2026-01-01", "2026-03-31", 100, "2026-05-01"),
            fact("2026-01-01", "2026-06-30", 210, "2026-08-01", fp="Q2"),
            fact("2026-01-01", "2026-09-30", 330, "2026-11-01", fp="Q3"),
            fact("2026-01-01", "2026-12-31", 460, "2027-02-01",
                 form="10-K", fp="FY"),
        ]
        return payload({"RevenueFromContractWithCustomerExcludingAssessedTax":
                        ("USD", rev)})

    def test_ytd_derivation_ttm_and_dirty_queue(self):
        # Cutoff before FY filing: quarters 100/110/120 only -> no TTM yet
        # via 4 quarters; annual absent -> insufficient.
        res = self.store.ingest_companyfacts(999, self.revenue_payload())
        self.assertTrue(res["dirty"])
        self.assertEqual(self.store.read(999)["status"], "pending")
        out = self.store.process_dirty(cutoff=epoch("2026-12-21"))
        self.assertEqual(out["processed"], [999])
        view = self.store.read(999)
        self.assertEqual(view["status"], "fresh")
        rev_q = view["data"]["metrics"]["revenueQuarter"]
        self.assertEqual(rev_q["value"], 120)  # 9m 330 - 6m 210, derived
        self.assertTrue(rev_q["derived"])
        self.assertIsNone(view["data"]["metrics"]["revenueTtm"]["value"])
        # After FY filed: 4 standalone quarters sum to TTM 460.
        self.clock.advance(60 * 86400)
        self.store.mark_dirty(999, "fy_filed")
        self.assertEqual(self.store.read(999)["status"], "stale")
        self.store.process_dirty()
        view = self.store.read(999)
        ttm = view["data"]["metrics"]["revenueTtm"]
        self.assertEqual(ttm["value"], 460)
        self.assertEqual(ttm["provenance"]["method"],
                         "four_standalone_quarters")
        derived = [p for p in ttm["provenance"]["periods"] if p["derived"]]
        self.assertEqual(len(derived), 3)  # Q2,Q3,Q4 derived, Q1 explicit
        self.assertTrue(all(p["accession"] for p in
                            ttm["provenance"]["periods"]))

    def test_annual_plus_ytd_ttm(self):
        rev = [
            fact("2025-01-01", "2025-12-31", 400, "2026-02-01",
                 form="10-K", fp="FY", fy=2025),
            fact("2025-01-01", "2025-06-30", 180, "2025-08-01", fp="Q2",
                 fy=2025),
            fact("2026-01-01", "2026-06-30", 220, "2026-08-01", fp="Q2"),
        ]
        self.store.ingest_companyfacts(888, payload(
            {"Revenues": ("USD", rev)}))
        self.store.process_dirty()
        ttm = self.store.read(888)["data"]["metrics"]["revenueTtm"]
        self.assertEqual(ttm["value"], 440)  # 400 + 220 - 180
        self.assertEqual(ttm["provenance"]["method"],
                         "annual_plus_ytd_minus_prior_ytd")

    def test_conflict_excluded_and_restatement_wins(self):
        rev = [
            fact("2026-01-01", "2026-03-31", 100, "2026-05-01"),
            fact("2026-01-01", "2026-03-31", 999, "2026-05-01",
                 accn="CONFLICT"),
            fact("2026-04-01", "2026-06-30", 110, "2026-08-01", fp="Q2"),
            fact("2026-04-01", "2026-06-30", 115, "2026-09-01", fp="Q2",
                 form="10-Q/A", accn="RESTATED"),
        ]
        self.store.ingest_companyfacts(777, payload(
            {"Revenues": ("USD", rev)}))
        self.store.process_dirty()
        q = self.store.read(777)["data"]["metrics"]["revenueQuarter"]
        self.assertEqual(q["value"], 115)  # later-filed restatement wins
        self.assertEqual(q["provenance"]["periods"][0]["accession"],
                         "RESTATED")

    def test_margins_fcf_roe_current_ratio(self):
        def qtrs(vals):
            spans = [("2026-01-01", "2026-03-31", "2026-05-01"),
                     ("2026-04-01", "2026-06-30", "2026-08-01"),
                     ("2026-07-01", "2026-09-30", "2026-11-01"),
                     ("2026-10-01", "2026-12-31", "2027-02-01")]
            return [fact(s, e, v, f) for (s, e, f), v in zip(spans, vals)]
        def instant(end, val, filed):
            return {"end": end, "val": val, "filed": filed, "form": "10-K",
                    "fp": "FY", "fy": 2026, "accn": f"I-{end}-{val}"}
        self.clock.advance(90 * 86400)
        self.store.ingest_companyfacts(666, payload({
            "Revenues": ("USD", qtrs([100, 100, 100, 100])),
            "GrossProfit": ("USD", qtrs([40, 40, 40, 40])),
            "NetIncomeLoss": ("USD", qtrs([10, 10, 10, 10])),
            "NetCashProvidedByUsedInOperatingActivities":
                ("USD", qtrs([15, 15, 15, 15])),
            "PaymentsToAcquirePropertyPlantAndEquipment":
                ("USD", qtrs([5, 5, 5, 5])),
            "AssetsCurrent": ("USD", [instant("2026-12-31", 200,
                                              "2027-02-01")]),
            "LiabilitiesCurrent": ("USD", [instant("2026-12-31", 100,
                                                   "2027-02-01")]),
            "StockholdersEquity": ("USD", [
                instant("2025-12-31", 300, "2026-02-01"),
                instant("2026-12-31", 500, "2027-02-01")]),
        }))
        self.store.process_dirty()
        m = self.store.read(666)["data"]["metrics"]
        self.assertEqual(m["revenueTtm"]["value"], 400)
        self.assertAlmostEqual(m["grossMarginTtm"]["value"], 0.4)
        self.assertEqual(m["fcfTtm"]["value"], 40)
        self.assertEqual(m["currentRatio"]["value"], 2.0)
        self.assertAlmostEqual(m["roeTtm"]["value"], 40 / 400)

    def test_no_facts_unavailable_and_reingest_not_dirty(self):
        self.assertEqual(self.store.read(12345)["status"], "unavailable")
        p = self.revenue_payload()
        self.store.ingest_companyfacts(999, p)
        self.store.process_dirty()
        again = self.store.ingest_companyfacts(999, p)
        self.assertEqual(again["factsNew"], 0)
        self.assertFalse(again["dirty"])
        self.assertEqual(self.store.read(999)["status"], "fresh")


if __name__ == "__main__":
    unittest.main()
