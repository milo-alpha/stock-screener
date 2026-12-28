import { describe, expect, test } from "bun:test";
import {
  metricStats,
  ownershipDistributionReport,
  summarizeOwnershipDistribution,
  summarizeYahooFallbackDiagnostic,
  type OwnershipDistributionRow,
  type YahooDiagnosticRow,
} from "./holders-distribution";

function row(
  symbol: string,
  patch: Partial<OwnershipDistributionRow> = {},
): OwnershipDistributionRow {
  return {
    symbol,
    status: "known",
    holderCount: 1000,
    institutionalPct: null,
    institutionalPctApprox: null,
    top10PctReported: 0.5,
    effectiveHolders: 25,
    hhi: 0.04,
    ...patch,
  };
}

describe("metricStats", () => {
  test("quantiles and null filtering", () => {
    const s = metricStats([0.5, null, 0.7, 0.9, 1.1]);
    expect(s.n).toBe(4);
    expect(s.min).toBe(0.5);
    expect(s.max).toBe(1.1);
    expect(s.median).toBeCloseTo(0.8);
  });
  test("empty -> all null", () => {
    expect(metricStats([null]).median).toBeNull();
  });
});

describe("summarizeOwnershipDistribution (synthetic)", () => {
  const report = summarizeOwnershipDistribution(
    [
      row("AAA", { institutionalPct: 1.09 }),
      row("BBB", { institutionalPct: 0.59 }),
      row("CCC", { institutionalPct: 0.92, institutionalPctApprox: null }),
      row("DDD", { institutionalPctApprox: 1.11 }),
      row("EEE", { institutionalPctApprox: 0.82 }),
      row("FFF", { status: "unknown", holderCount: null, top10PctReported: null }),
    ],
    {
      runId: "test-run",
      periodOfReport: "2026-09-30",
      cutoffAt: "2026-11-30T00:00:00+00:00",
      poolSize: 6,
    },
  );

  test(">100% flagged and excluded from strict stats, never clamped", () => {
    const strict = report.metrics.institutionalPctStrict;
    expect(strict.eligibleN).toBe(3);
    expect(strict.n).toBe(2);
    expect(strict.excludedOver100Count).toBe(1);
    expect(strict.excludedOver100Symbols).toEqual(["AAA"]);
    expect(strict.max).toBeCloseTo(0.92);
    expect(strict.median).toBeCloseTo(0.755);
    expect(
      report.institutionalPctBuckets.find((b) => b.label === ">100% flagged")
        ?.count,
    ).toBe(1);
    // Normal buckets + flagged bucket reconcile to eligible strict rows.
    expect(
      report.institutionalPctBuckets.reduce((a, b) => a + b.count, 0),
    ).toBe(strict.eligibleN);
  });

  test("approx is a separate row, its >100% excluded the same way", () => {
    const approx = report.metrics.institutionalPctApprox;
    expect(approx.eligibleN).toBe(2);
    expect(approx.n).toBe(1);
    expect(approx.excludedOver100Count).toBe(1);
    expect(approx.median).toBeCloseTo(0.82);
    // Approx never leaks into strict.
    expect(report.metrics.institutionalPctStrict.eligibleN).toBe(3);
  });

  test("unknown stays unknown, never zero", () => {
    expect(report.knownCount).toBe(5);
    expect(report.unknownCount).toBe(1);
    expect(report.unknownSymbols).toEqual(["FFF"]);
    expect(report.metrics.holderCount.n).toBe(5);
    expect(report.denominatorNoUsableCount).toBe(0);
  });
});

describe("ownershipDistributionReport (pinned SEC 13F run)", () => {
  const report = ownershipDistributionReport();

  test("coverage 514/518 known, 4 no-CUSIP unknown", () => {
    expect(report.source).toBe("sec_13f_pinned_ownership");
    expect(report.runId).toBe("own-12393db3d59fd599");
    expect(report.periodOfReport).toBe("2026-09-30");
    expect(report.cutoffAt.startsWith("2026-11-30")).toBe(true);
    expect(report.poolSize).toBe(518);
    expect(report.knownCount).toBe(514);
    expect(report.unknownCount).toBe(4);
    expect(report.unknownSymbols).toEqual(["ANT", "MDLN", "SYY", "VYLR"]);
    expect(report.coveragePct).toBeCloseTo(99.227, 2);
  });

  test("holder count / top10 / effective / HHI over all 514 known", () => {
    expect(report.metrics.holderCount.n).toBe(514);
    expect(report.metrics.holderCount.median).toBe(1206);
    expect(report.metrics.top10PctReported.n).toBe(514);
    expect(report.metrics.top10PctReported.median).toBeCloseTo(0.495559, 5);
    expect(report.metrics.effectiveHolders.n).toBe(514);
    expect(report.metrics.hhi.n).toBe(514);
    expect(
      report.holderCountBuckets.reduce((a, b) => a + b.count, 0),
    ).toBe(514);
  });

  test("strict n=246, 20 over-100% excluded from median/range/buckets", () => {
    const strict = report.metrics.institutionalPctStrict;
    expect(strict.eligibleN).toBe(246);
    expect(strict.excludedOver100Count).toBe(20);
    expect(strict.excludedOver100Symbols).toHaveLength(20);
    expect(strict.n).toBe(226);
    expect(strict.max).not.toBeNull();
    expect(strict.max as number).toBeLessThanOrEqual(1);
    expect(strict.median).toBeCloseTo(0.849403, 5);
    expect(
      report.institutionalPctBuckets.find((b) => b.label === ">100% flagged")
        ?.count,
    ).toBe(20);
    expect(
      report.institutionalPctBuckets.reduce((a, b) => a + b.count, 0),
    ).toBe(246);
  });

  test("approx n=16 separate, 2 over-100% excluded; 252 no usable denominator", () => {
    const approx = report.metrics.institutionalPctApprox;
    expect(approx.eligibleN).toBe(16);
    expect(approx.excludedOver100Count).toBe(2);
    expect(approx.excludedOver100Symbols).toEqual(["COO", "FDS"]);
    expect(approx.n).toBe(14);
    expect(approx.max as number).toBeLessThanOrEqual(1);
    expect(report.denominatorNoUsableCount).toBe(252);
  });
});

describe("Yahoo fallback diagnostic (demoted, exact stale figures retained)", () => {
  // Fixture mirrors the production cache state Karlos flagged:
  // 37/518 cached, report 2026-09-30, last retrieval 21/12 11:05
  // (Asia/Hong_Kong = 03:05Z), 9 rows above 100%.
  const rows: YahooDiagnosticRow[] = Array.from({ length: 37 }, (_, i) => ({
    symbol: `S${String(i).padStart(2, "0")}`,
    fetchedAt:
      i === 36 ? "2026-12-21T03:05:00.000Z" : "2026-12-20T03:05:00.000Z",
    reportDate: "2026-09-30",
    institutionsPct: i < 9 ? 1.01 + i * 0.01 : 0.8,
  }));
  const diag = summarizeYahooFallbackDiagnostic(rows, 518);

  test("exact figures: 37/518, 7.1%, 481 remaining, 9 over-100% unclipped", () => {
    expect(diag.cachedCount).toBe(37);
    expect(diag.poolSize).toBe(518);
    expect(diag.coveragePct).toBeCloseTo(7.143, 2);
    expect(diag.remainingCount).toBe(481);
    expect(diag.reportDateMin).toBe("2026-09-30");
    expect(diag.reportDateMax).toBe("2026-09-30");
    expect(diag.fetchedAtMax).toBe("2026-12-21T03:05:00.000Z");
    expect(diag.over100Count).toBe(9);
    expect(diag.over100MaxPct).toBeCloseTo(1.09);
  });

  test("default SEC report carries no Yahoo sample headline fields", () => {
    const report = ownershipDistributionReport();
    expect(report.knownCount + report.unknownCount).toBe(518);
    expect(report).not.toHaveProperty("sampleSize");
    expect(report).not.toHaveProperty("thresholdTrials");
    expect(report).not.toHaveProperty("fetchedAtMax");
    expect(report.metrics.institutionalPctStrict.eligibleN).toBe(246);
  });
});
