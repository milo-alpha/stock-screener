// SEC 13F primary ownership distribution over the pinned ownership
// run embedded in ownership-data.json (own-12393db3d59fd599, period
// 2026-09-30, cutoff 2026-11-30). This replaces the old Yahoo-cache
// sample card of stale cached rows: Yahoo holders are scheduler-only
// fallback in the per-symbol detail and never form a distribution
// sample here, and no Yahoo fetch is triggered.
//
// Unknown is never coerced: ANT/MDLN/SYY/VYLR have no CUSIP mapping
// and stay unknown (never zero). Strict institutional % uses an XBRL
// shares-outstanding denominator within 7 days of period end
// (n=246); the 8–30 day approximate % (n=16) is a separate labelled
// row and never merged into strict. Reported shares over 100% of
// outstanding (strict 20, approx 2) are flagged — denominator /
// reporting mismatch — never clamped, and excluded from the median,
// quartiles, range and normal buckets, with only a separate flagged
// bucket count shown. Diagnostic only: nothing here gates CAN SLIM
// I (official I is the enforced I v1 outcome) and no composite
// score is computed.
import { OWNERSHIP_META, OWNERSHIP_TICKERS } from "./ownership";

export interface MetricStats {
  n: number;
  min: number | null;
  p25: number | null;
  median: number | null;
  p75: number | null;
  max: number | null;
  mean: number | null;
}

export interface DistributionMetric extends MetricStats {
  /** Rows with a value before >100% exclusion (stats n may be lower). */
  eligibleN: number;
  excludedOver100Count: number;
  excludedOver100Symbols: string[];
}

export interface Bucket {
  label: string;
  count: number;
}

export interface OwnershipDistributionRow {
  symbol: string;
  status: string;
  holderCount: number | null;
  institutionalPct: number | null;
  institutionalPctApprox: number | null;
  top10PctReported: number | null;
  effectiveHolders: number | null;
  hhi: number | null;
}

export interface OwnershipDistribution {
  source: "sec_13f_pinned_ownership";
  runId: string;
  periodOfReport: string;
  cutoffAt: string;
  poolSize: number;
  knownCount: number;
  unknownCount: number;
  unknownSymbols: string[];
  coveragePct: number;
  /** Known rows with neither a strict (≤7d) nor approx (8–30d) denominator. */
  denominatorNoUsableCount: number;
  metrics: {
    holderCount: DistributionMetric;
    institutionalPctStrict: DistributionMetric;
    institutionalPctApprox: DistributionMetric;
    top10PctReported: DistributionMetric;
    effectiveHolders: DistributionMetric;
    hhi: DistributionMetric;
  };
  institutionalPctBuckets: Bucket[];
  holderCountBuckets: Bucket[];
}

function quantile(sorted: number[], q: number): number {
  const pos = (sorted.length - 1) * q;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  const loV = sorted[lo] ?? 0;
  const hiV = sorted[hi] ?? loV;
  return loV + (hiV - loV) * (pos - lo);
}

export function metricStats(values: (number | null)[]): MetricStats {
  const xs = values
    .filter((v): v is number => v !== null && Number.isFinite(v))
    .sort((a, b) => a - b);
  if (xs.length === 0) {
    return { n: 0, min: null, p25: null, median: null, p75: null, max: null, mean: null };
  }
  return {
    n: xs.length,
    min: xs[0] ?? null,
    p25: quantile(xs, 0.25),
    median: quantile(xs, 0.5),
    p75: quantile(xs, 0.75),
    max: xs[xs.length - 1] ?? null,
    mean: xs.reduce((a, b) => a + b, 0) / xs.length,
  };
}

function plainMetric(values: (number | null)[]): DistributionMetric {
  const stats = metricStats(values);
  return {
    ...stats,
    eligibleN: stats.n,
    excludedOver100Count: 0,
    excludedOver100Symbols: [],
  };
}

// Percentage-of-outstanding metric: >100% rows are flagged and
// excluded from every statistic (never clamped to 100%).
function pctMetric(
  entries: { symbol: string; value: number | null }[],
): DistributionMetric {
  const present = entries.filter(
    (e): e is { symbol: string; value: number } =>
      e.value !== null && Number.isFinite(e.value),
  );
  const over = present.filter((e) => e.value > 1);
  const included = present.filter((e) => e.value <= 1);
  return {
    ...metricStats(included.map((e) => e.value)),
    eligibleN: present.length,
    excludedOver100Count: over.length,
    excludedOver100Symbols: over.map((e) => e.symbol).sort(),
  };
}

const COUNT_BUCKETS: [string, number, number][] = [
  ["<100", 0, 100],
  ["100–499", 100, 500],
  ["500–999", 500, 1000],
  ["1,000–2,999", 1000, 3000],
  ["≥3,000", 3000, Infinity],
];

function countBuckets(values: (number | null)[]): Bucket[] {
  return COUNT_BUCKETS.map(([label, lo, hi]) => ({
    label,
    count: values.filter(
      (v): v is number => v !== null && Number.isFinite(v) && v >= lo && v < hi,
    ).length,
  }));
}

function strictPctBuckets(
  entries: { symbol: string; value: number | null }[],
): Bucket[] {
  const present = entries
    .map((e) => e.value)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const inRange = (lo: number, hi: number, inclusiveHi = false) =>
    present.filter((v) => v >= lo && (inclusiveHi ? v <= hi : v < hi)).length;
  return [
    { label: "<50%", count: inRange(0, 0.5) },
    { label: "50–70%", count: inRange(0.5, 0.7) },
    { label: "70–85%", count: inRange(0.7, 0.85) },
    { label: "85–100%", count: inRange(0.85, 1, true) },
    // Separate flagged bucket: counted, but excluded from the stats.
    { label: ">100% flagged", count: present.filter((v) => v > 1).length },
  ];
}

export function summarizeOwnershipDistribution(
  rows: OwnershipDistributionRow[],
  meta: { runId: string; periodOfReport: string; cutoffAt: string; poolSize: number },
): OwnershipDistribution {
  const known = rows.filter((r) => r.status === "known");
  const unknownSymbols = rows
    .filter((r) => r.status !== "known")
    .map((r) => r.symbol)
    .sort();
  const strict = pctMetric(
    known.map((r) => ({ symbol: r.symbol, value: r.institutionalPct })),
  );
  const approx = pctMetric(
    known.map((r) => ({ symbol: r.symbol, value: r.institutionalPctApprox })),
  );
  return {
    source: "sec_13f_pinned_ownership",
    runId: meta.runId,
    periodOfReport: meta.periodOfReport,
    cutoffAt: meta.cutoffAt,
    poolSize: meta.poolSize,
    knownCount: known.length,
    unknownCount: unknownSymbols.length,
    unknownSymbols,
    coveragePct: meta.poolSize > 0 ? (known.length / meta.poolSize) * 100 : 0,
    denominatorNoUsableCount:
      known.length - strict.eligibleN - approx.eligibleN,
    metrics: {
      holderCount: plainMetric(known.map((r) => r.holderCount)),
      institutionalPctStrict: strict,
      institutionalPctApprox: approx,
      top10PctReported: plainMetric(known.map((r) => r.top10PctReported)),
      effectiveHolders: plainMetric(known.map((r) => r.effectiveHolders)),
      hhi: plainMetric(known.map((r) => r.hhi)),
    },
    institutionalPctBuckets: strictPctBuckets(
      known.map((r) => ({ symbol: r.symbol, value: r.institutionalPct })),
    ),
    holderCountBuckets: countBuckets(known.map((r) => r.holderCount)),
  };
}

export function ownershipDistributionReport(): OwnershipDistribution {
  const rows: OwnershipDistributionRow[] = Object.entries(OWNERSHIP_TICKERS).map(
    ([symbol, row]) => ({
      symbol,
      status: row.status,
      holderCount: row.concentration?.holderCount ?? null,
      institutionalPct: row.institutionalPct ?? null,
      institutionalPctApprox: row.institutionalPctApprox ?? null,
      top10PctReported: row.concentration?.top10PctReported ?? null,
      effectiveHolders: row.concentration?.effectiveHolders ?? null,
      hhi: row.concentration?.hhi ?? null,
    }),
  );
  return summarizeOwnershipDistribution(rows, {
    runId: OWNERSHIP_META.runId,
    periodOfReport: OWNERSHIP_META.periodOfReport,
    cutoffAt: OWNERSHIP_META.cutoffAt,
    poolSize: OWNERSHIP_META.universeCount,
  });
}

// ---- Yahoo fallback diagnostics (demoted, collapsed in UI) ----
// Read-only summary of whatever Yahoo rows are already in
// holders_cache. This is stale fallback evidence only: it never
// feeds the SEC distribution above, any median, canonical
// ownership, the screener, exports, or CAN SLIM I, and reading it
// triggers no Yahoo fetch and enqueues no scheduler job. >100%
// values are shown as received (unclipped) inside this diagnostic
// only, labelled stale fallback.
export interface YahooDiagnosticRow {
  symbol: string;
  fetchedAt: string;
  reportDate: string | null;
  institutionsPct: number | null;
}

export interface YahooFallbackDiagnostic {
  cachedCount: number;
  poolSize: number;
  coveragePct: number;
  remainingCount: number;
  reportDateMin: string | null;
  reportDateMax: string | null;
  fetchedAtMax: string | null;
  over100Count: number;
  over100Symbols: string[];
  /** Highest institutions % as received (unclipped), diagnostic only. */
  over100MaxPct: number | null;
}

export function summarizeYahooFallbackDiagnostic(
  rows: YahooDiagnosticRow[],
  poolSize: number,
): YahooFallbackDiagnostic {
  const reportDates = rows
    .map((r) => r.reportDate)
    .filter((d): d is string => d !== null)
    .sort();
  const over = rows.filter(
    (r) => r.institutionsPct !== null && r.institutionsPct > 1,
  );
  return {
    cachedCount: rows.length,
    poolSize,
    coveragePct: poolSize > 0 ? (rows.length / poolSize) * 100 : 0,
    remainingCount: Math.max(0, poolSize - rows.length),
    reportDateMin: reportDates[0] ?? null,
    reportDateMax: reportDates[reportDates.length - 1] ?? null,
    fetchedAtMax: rows.map((r) => r.fetchedAt).sort()[rows.length - 1] ?? null,
    over100Count: over.length,
    over100Symbols: over.map((r) => r.symbol).sort(),
    over100MaxPct:
      over.length > 0
        ? Math.max(...over.map((r) => r.institutionsPct ?? 0))
        : null,
  };
}
