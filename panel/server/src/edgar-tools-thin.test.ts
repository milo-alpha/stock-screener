// Logic tests for the EdgarTools thin layer (run:
// bun test server/src/edgar-tools-thin.test.ts). Fixtures use real
// AAPL EDGAR values verified 2026-12-19 (FY2026 revenue $478.834B,
// diluted EPS 8.98, current assets $173.857B / current liabilities
// $169.915B -> current ratio 1.023) and a trimmed real Form 4
// ownership document shape.
import { describe, expect, test } from "bun:test";
import {
buildFundamentals,
parseForm4,
summarizeInsider,
type CompanyFacts,
type FactPoint,
} from "./edgar-tools-thin";

const pt = (
  start: string | undefined,
  end: string,
  val: number,
  form = "10-K",
  fp = "FY",
  filed = "2026-10-30",
): FactPoint => ({ start, end, val, form, fp, filed });

function aaplFacts(): CompanyFacts {
  const usd = (points: FactPoint[]) => ({ units: { USD: points } });
  return {
    entityName: "Apple Inc.",
    facts: {
      "us-gaap": {
        RevenueFromContractWithCustomerExcludingAssessedTax: usd([
          pt("2024-09-29", "2025-09-27", 416_161_000_000),
          pt("2025-09-28", "2026-09-26", 478_834_000_000),
          // Single quarter AND year-to-date cumulative share an end
          // date in a 10-Q; duration must keep them apart.
          pt("2026-03-29", "2026-06-27", 109_417_000_000, "10-Q", "Q3", "2026-07-31"),
          pt("2025-09-28", "2026-06-27", 364_357_000_000, "10-Q", "Q3", "2026-07-31"),
          pt("2025-03-30", "2025-06-28", 94_036_000_000, "10-Q", "Q3", "2025-07-31"),
        ]),
        GrossProfit: usd([pt("2025-09-28", "2026-09-26", 233_602_000_000)]),
        OperatingIncomeLoss: usd([
          pt("2025-09-28", "2026-09-26", 158_063_000_000),
        ]),
        NetIncomeLoss: usd([pt("2025-09-28", "2026-09-26", 132_175_000_000)]),
        NetCashProvidedByUsedInOperatingActivities: usd([
          pt("2025-09-28", "2026-09-26", 145_097_000_000),
        ]),
        PaymentsToAcquirePropertyPlantAndEquipment: usd([
          pt("2025-09-28", "2026-09-26", 9_041_000_000),
        ]),
        EarningsPerShareDiluted: {
          units: {
            "USD/shares": [
              pt("2025-09-28", "2026-09-26", 8.98),
              pt("2026-03-29", "2026-06-27", 2.02, "10-Q", "Q3", "2026-07-31"),
              pt("2025-03-30", "2025-06-28", 1.57, "10-Q", "Q3", "2025-07-31"),
            ],
          },
        },
        AssetsCurrent: usd([pt(undefined, "2026-09-26", 173_857_000_000)]),
        LiabilitiesCurrent: usd([
          pt(undefined, "2026-09-26", 169_915_000_000),
        ]),
        Assets: usd([pt(undefined, "2026-09-26", 404_548_000_000)]),
        Liabilities: usd([pt(undefined, "2026-09-26", 292_455_000_000)]),
        StockholdersEquity: usd([
          pt(undefined, "2025-09-27", 73_733_000_000),
          pt(undefined, "2026-09-26", 112_093_000_000),
        ]),
        CashAndCashEquivalentsAtCarryingValue: usd([
          pt(undefined, "2026-09-26", 36_305_000_000),
        ]),
      },
    },
  };
}

describe("buildFundamentals (AAPL verified values)", () => {
  const panel = buildFundamentals(aaplFacts());

  test("annual revenue/EPS and YoY", () => {
    expect(panel.entityName).toBe("Apple Inc.");
    expect(panel.annual?.end).toBe("2026-09-26");
    expect(panel.annual?.revenue).toBe(478_834_000_000);
    expect(panel.annual?.revenueYoy).toBeCloseTo(478_834 / 416_161 - 1, 6);
    expect(panel.annual?.epsDiluted).toBe(8.98);
  });

  test("margins, FCF, ROE computed same-period", () => {
    expect(panel.annual?.grossMargin).toBeCloseTo(233_602 / 478_834, 6);
    expect(panel.annual?.operatingMargin).toBeCloseTo(158_063 / 478_834, 6);
    expect(panel.annual?.netMargin).toBeCloseTo(132_175 / 478_834, 6);
    expect(panel.annual?.fcf).toBe(145_097_000_000 - 9_041_000_000);
    expect(panel.annual?.roe).toBeCloseTo(
      132_175_000_000 / ((112_093_000_000 + 73_733_000_000) / 2),
      6,
    );
  });

  test("quarter picks single-quarter fact, not YTD cumulative", () => {
    expect(panel.quarter?.end).toBe("2026-06-27");
    expect(panel.quarter?.revenue).toBe(109_417_000_000);
    expect(panel.quarter?.revenueYoy).toBeCloseTo(109_417 / 94_036 - 1, 6);
    expect(panel.quarter?.epsDiluted).toBe(2.02);
  });

  test("balance: current ratio 1.023, debt/equity, cash", () => {
    expect(panel.balance?.currentRatio).toBeCloseTo(173_857 / 169_915, 6);
    expect(panel.balance?.currentRatio).toBeCloseTo(1.023, 3);
    expect(panel.balance?.debtToEquity).toBeCloseTo(292_455 / 112_093, 6);
    expect(panel.balance?.cash).toBe(36_305_000_000);
  });

  test("missing us-gaap yields nulls, not fabricated values", () => {
    const empty = buildFundamentals({ entityName: "X", facts: {} });
    expect(empty.annual).toBeNull();
    expect(empty.quarter).toBeNull();
    expect(empty.balance).toBeNull();
  });

  test("stale single-quarter series is dropped, not shown as latest", () => {
    const facts = aaplFacts();
    const gaap = facts.facts?.["us-gaap"];
    if (gaap) {
      // JPM-shaped: quarterly revenue tagging stopped in 2014.
      gaap["RevenueFromContractWithCustomerExcludingAssessedTax"] = {
        units: {
          USD: [
            pt("2024-09-29", "2025-09-27", 416_161_000_000),
            pt("2025-09-28", "2026-09-26", 478_834_000_000),
            pt("2014-07-01", "2014-09-30", 24_246_000_000, "10-Q", "Q3", "2014-11-03"),
          ],
        },
      };
      gaap["EarningsPerShareDiluted"] = {
        units: { "USD/shares": [pt("2025-09-28", "2026-09-26", 8.98)] },
      };
    }
    expect(buildFundamentals(facts).quarter).toBeNull();
  });

  test("EUR reporter (ASML-shaped) keeps currency, not relabelled USD", () => {
    const eur = (points: FactPoint[]) => ({ units: { EUR: points } });
    const panel = buildFundamentals({
      entityName: "ASML HOLDING NV",
      facts: {
        "us-gaap": {
          RevenueFromContractWithCustomerExcludingAssessedTax: eur([
            pt("2024-01-01", "2024-12-31", 28_263_000_000, "20-F"),
            pt("2025-01-01", "2025-12-31", 32_667_000_000, "20-F"),
          ]),
          NetIncomeLoss: eur([pt("2025-01-01", "2025-12-31", 9_609_000_000, "20-F")]),
          EarningsPerShareDiluted: {
            units: { "EUR/shares": [pt("2025-01-01", "2025-12-31", 24.73, "20-F")] },
          },
        },
      },
    });
    expect(panel.currency).toBe("EUR");
    expect(panel.annual?.revenue).toBe(32_667_000_000);
    expect(panel.annual?.epsDiluted).toBe(24.73);
    expect(panel.annual?.netMargin).toBeCloseTo(9_609 / 32_667, 6);
  });

  test("IFRS reporter (CCEP-shaped) resolves via ifrs-full tags", () => {
    const eur = (points: FactPoint[]) => ({ units: { EUR: points } });
    const panel = buildFundamentals({
      entityName: "COCA-COLA EUROPACIFIC PARTNERS plc",
      facts: {
        "ifrs-full": {
          Revenue: eur([
            pt("2024-01-01", "2024-12-31", 19_800_000_000, "20-F"),
            pt("2025-01-01", "2025-12-31", 20_900_000_000, "20-F"),
          ]),
          ProfitLoss: eur([pt("2025-01-01", "2025-12-31", 1_700_000_000, "20-F")]),
          CurrentAssets: eur([pt(undefined, "2025-12-31", 6_000_000_000, "20-F")]),
          CurrentLiabilities: eur([pt(undefined, "2025-12-31", 8_000_000_000, "20-F")]),
          Assets: eur([pt(undefined, "2025-12-31", 45_000_000_000, "20-F")]),
        },
      },
    });
    expect(panel.taxonomy).toBe("ifrs-full");
    expect(panel.currency).toBe("EUR");
    expect(panel.annual?.revenue).toBe(20_900_000_000);
    expect(panel.balance?.currentRatio).toBeCloseTo(0.75, 6);
  });

  test("margin is null when numerator period differs", () => {
    const facts = aaplFacts();
    const gaap = facts.facts?.["us-gaap"];
    if (gaap) {
      gaap["GrossProfit"] = {
        units: { USD: [pt("2024-09-29", "2025-09-27", 195_201_000_000)] },
      };
    }
    expect(buildFundamentals(facts).annual?.grossMargin).toBeNull();
  });
});

const FORM4_XML = `<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Doe &amp; Jane</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>false</isDirector><isOfficer>true</isOfficer>
      <isTenPercentOwner>false</isTenPercentOwner>
      <officerTitle>Chief Financial Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <aff10b5One>true</aff10b5One>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-15</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>250.5</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-15</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>239</value></transactionShares>
        <transactionPricePerShare><footnoteId id="F1"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-14</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>100</value></transactionShares>
        <transactionPricePerShare><value>240</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction></derivativeTransaction>
  </derivativeTable>
</ownershipDocument>`;

describe("Form 4 insider proxy", () => {
  const filing = parseForm4(
    FORM4_XML,
    "2026-12-17",
    "0001140361-26-048649",
    "https://www.sec.gov/Archives/edgar/data/320193/000114036126048649/0001140361-26-048649-index.html",
  );

  test("parses owner, role, 10b5-1, transactions", () => {
    expect(filing.ownerName).toBe("Doe & Jane");
    expect(filing.officerTitle).toBe("Chief Financial Officer");
    expect(filing.isOfficer).toBe(true);
    expect(filing.plan10b51).toBe(true);
    expect(filing.transactions).toHaveLength(3);
    expect(filing.derivativeCount).toBe(1);
    // Footnote-only price (option exercise) stays null, not 0.
    expect(filing.transactions[1]?.price).toBeNull();
  });

  test("summary counts only P/S as buy/sell; M is other", () => {
    const s = summarizeInsider([filing], 5);
    expect(s.filingCount).toBe(5);
    expect(s.parsedCount).toBe(1);
    expect(s.buys).toEqual({ txns: 1, shares: 100, value: 24_000 });
    expect(s.sells).toEqual({ txns: 1, shares: 1000, value: 250_500 });
    expect(s.otherTxns).toBe(1);
    expect(s.codeCounts).toEqual({ S: 1, M: 1, P: 1 });
  });
});
