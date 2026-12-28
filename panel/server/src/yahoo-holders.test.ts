import { describe, expect, test } from "bun:test";
import { parseHolders } from "./yahoo-holders";

// Trimmed from the live AAPL quoteSummary response verified
// 2026-12-19 (institutionOwnership + majorHoldersBreakdown).
const AAPL = {
  quoteSummary: {
    result: [
      {
        institutionOwnership: {
          maxAge: 1,
          ownershipList: [
            {
              maxAge: 1,
              reportDate: { raw: 1790726400, fmt: "2026-09-30" },
              organization: "Blackrock Inc.",
              pctHeld: { raw: 0.0796, fmt: "7.96%" },
              position: { raw: 1157077341, fmt: "1.16B" },
              value: { raw: 391508672151, fmt: "391.51B" },
              pctChange: { raw: -0.0051, fmt: "-0.51%" },
            },
            {
              maxAge: 1,
              reportDate: { raw: 1782864000, fmt: "2026-06-30" },
              organization: "Vanguard Capital Management LLC",
              pctHeld: { raw: 0.0657, fmt: "6.57%" },
              position: { raw: 955227784, fmt: "955.23M" },
              value: { raw: 323210859001, fmt: "323.21B" },
              pctChange: { raw: -0.004, fmt: "-0.40%" },
            },
          ],
        },
        majorHoldersBreakdown: {
          maxAge: 1,
          insidersPercentHeld: { raw: 0.01686, fmt: "1.69%" },
          institutionsPercentHeld: { raw: 0.66543996, fmt: "66.54%" },
          institutionsFloatPercentHeld: { raw: 0.67684996, fmt: "67.68%" },
          institutionsCount: { raw: 7809, fmt: "7.81k" },
        },
      },
    ],
    error: null,
  },
};

describe("parseHolders", () => {
  test("parses institutions, breakdown and report-date range", () => {
    const d = parseHolders(AAPL);
    expect(d).not.toBeNull();
    expect(d?.institutions).toHaveLength(2);
    expect(d?.institutions[0]?.organization).toBe("Blackrock Inc.");
    expect(d?.institutions[0]?.pctHeld).toBeCloseTo(0.0796);
    expect(d?.institutions[0]?.pctChange).toBeCloseTo(-0.0051);
    // Latest report date is the headline timestamp; a span is kept.
    expect(d?.reportDate).toBe("2026-09-30");
    expect(d?.earliestReportDate).toBe("2026-06-30");
    expect(d?.breakdown?.institutionsPct).toBeCloseTo(0.66544, 4);
    expect(d?.breakdown?.institutionsFloatPct).toBeCloseTo(0.67685, 4);
    expect(d?.breakdown?.insidersPct).toBeCloseTo(0.01686);
    expect(d?.breakdown?.institutionsCount).toBe(7809);
  });

  test("single report date leaves earliest null", () => {
    const body = structuredClone(AAPL);
    const list =
      body.quoteSummary.result[0]?.institutionOwnership.ownershipList ?? [];
    const second = list[1];
    if (second) second.reportDate = { raw: 1790726400, fmt: "2026-09-30" };
    const d = parseHolders(body);
    expect(d?.reportDate).toBe("2026-09-30");
    expect(d?.earliestReportDate).toBeNull();
  });

  test("error payload and empty modules fall back to null (unknown)", () => {
    expect(
      parseHolders({
        quoteSummary: { result: null, error: { code: "Not Found" } },
      }),
    ).toBeNull();
    expect(
      parseHolders({ quoteSummary: { result: [{}], error: null } }),
    ).toBeNull();
    expect(parseHolders(null)).toBeNull();
    expect(parseHolders({})).toBeNull();
  });

  test("breakdown-only payload still parses with no report date", () => {
    const d = parseHolders({
      quoteSummary: {
        result: [
          {
            majorHoldersBreakdown: {
              institutionsPercentHeld: { raw: 0.5, fmt: "50%" },
              institutionsCount: { raw: 123, fmt: "123" },
            },
          },
        ],
        error: null,
      },
    });
    expect(d?.institutions).toHaveLength(0);
    expect(d?.reportDate).toBeNull();
    expect(d?.breakdown?.institutionsPct).toBe(0.5);
  });
});
