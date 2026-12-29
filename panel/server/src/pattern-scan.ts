// Pattern Scan + per-stock RR (2026-12-28): trimmed embedded copy of
// engine output ~/workspace/stock-screener/outputs/pattern-scan.json
// (muse.pattern_engine.v1 / muse.chart_patterns.v4, asOf 2026-12-21,
// 518 stocks, daily/weekly/monthly). Descriptive geometry only:
// detectors unvalidated, quality 0-100 is geometric fit (NOT a win
// probability), RR is level arithmetic (entry/trigger, stop, measured
// target), NOT advice. 1H/4H are unavailable_no_source — no intraday
// source is connected; nothing is scraped or fabricated.
//
// Catalog keeps every existing detector and adds the mainstream
// zero-hit detectors (CUP_HANDLE, ISLAND_REVERSAL_TOP/BOTTOM) as
// honest 0-count tiles so spec'd-but-quiet patterns stay discoverable.
// CHANNEL is the flat-channel tile (CHANNEL_UP/DOWN split out);
// SYMMETRIC_TRIANGLE_BULLISH/BEARISH are pre-pattern-trend context
// variants of the generic symmetric triangle. Counts are signal
// counts; detectors overlap by design.
import data from "./pattern-scan-data.json";

export type PatternTimeframe = "daily" | "weekly" | "monthly";
export type PatternStatus5 =
  | "forming"
  | "just_breakout"
  | "confirmed"
  | "extended"
  | "expired";

export interface PatternEntry {
  pattern: string;
  nameZh: string;
  direction: "bullish" | "bearish" | "neutral";
  status5: PatternStatus5;
  quality: number;
  trigger: number | null;
  stop: number | null;
  target: number | null;
  distPct: number | null;
  timeframe: string;
  rr: number | null;
  rrStatus: string;
  rrReason: string | null;
  entry: number | null;
  riskPct: number | null;
  rewardPct: number | null;
  trendGate?: string | null;
  legacyState?: string | null;
}

interface PatternRow {
  bestActive: PatternEntry | null;
  bestRr: PatternEntry | null;
  timeframes: Record<PatternTimeframe, PatternEntry[]>;
}

const ROWS = data.rows as unknown as Record<string, PatternRow>;

export const PATTERN_SCAN_META = {
  version: data.version,
  chartPatternVersion: data.chartPatternVersion,
  asOf: data.asOf,
  universeCount: data.universeCount,
  stocksWithBestActive: data.stocksWithBestActive,
  disclaimer: data.disclaimer,
  intradayNote: data.intraday.note,
} as const;

export const PATTERN_CATALOG = data.catalog as {
  pattern: string;
  nameZh: string;
  direction: "bullish" | "bearish" | "neutral";
}[];

/** Per-stock best-active / best-RR summary for the screener row + detail.
 *  bestActive = active (forming/just_breakout/confirmed) pattern with
 *  known RR ranked status -> quality -> RR; bestRr = max-RR active
 *  pattern, reported separately so "best" is not cherry-picked by
 *  tight stops. Null + reason when no active pattern has a known RR. */
export function patternSummaryFor(symbol: string): {
  bestActive: PatternEntry | null;
  bestRr: PatternEntry | null;
  unknownReason: string | null;
} {
  const row = ROWS[symbol];
  if (!row) {
    return { bestActive: null, bestRr: null, unknownReason: "not_in_pattern_scan" };
  }
  return {
    bestActive: row.bestActive,
    bestRr: row.bestRr,
    unknownReason: row.bestActive ? null : "no_active_pattern_with_known_rr",
  };
}

export function stockPatterns(symbol: string): {
  symbol: string;
  bestActive: PatternEntry | null;
  bestRr: PatternEntry | null;
  unknownReason: string | null;
  timeframes: Record<PatternTimeframe, PatternEntry[]>;
} {
  const row = ROWS[symbol];
  const summary = patternSummaryFor(symbol);
  return {
    symbol,
    ...summary,
    timeframes: row?.timeframes ?? { daily: [], weekly: [], monthly: [] },
  };
}

export interface PatternScanQuery {
  timeframe: PatternTimeframe | "1H" | "4H";
  status: PatternStatus5 | "all";
  minQuality: number;
  pattern: string | null;
}

export interface PatternScanStock extends PatternEntry {
  symbol: string;
}

/** Grid counts + (when a pattern tile is tapped) its stock list,
 *  filtered by timeframe / status5 / geometric-fit quality floor.
 *  1H/4H return unavailable with zero counts, never fabricated. */
export function patternScan(q: PatternScanQuery): {
  unavailable: boolean;
  totalSignals: number;
  counts: { pattern: string; nameZh: string; direction: string; count: number }[];
  stocks: PatternScanStock[];
} {
  const counts = PATTERN_CATALOG.map((c) => ({ ...c, count: 0 }));
  if (q.timeframe === "1H" || q.timeframe === "4H") {
    return { unavailable: true, totalSignals: 0, counts, stocks: [] };
  }
  const byPattern = new Map(counts.map((c) => [c.pattern, c]));
  const stocks: PatternScanStock[] = [];
  let totalSignals = 0;
  for (const [symbol, row] of Object.entries(ROWS)) {
    for (const p of row.timeframes[q.timeframe]) {
      if (q.status !== "all" && p.status5 !== q.status) continue;
      if (p.quality < q.minQuality) continue;
      totalSignals += 1;
      const c = byPattern.get(p.pattern);
      if (c) c.count += 1;
      if (q.pattern && p.pattern === q.pattern) stocks.push({ symbol, ...p });
    }
  }
  stocks.sort(
    (a, b) => b.quality - a.quality || (b.rr ?? -1) - (a.rr ?? -1) || a.symbol.localeCompare(b.symbol),
  );
  return { unavailable: false, totalSignals, counts, stocks };
}

/** Slim per-stock pattern entries for the main screener's unified
 *  pattern conditions (Phase 6): every daily/weekly/monthly instance,
 *  grouped same-instance evaluation client-side. nameZh is derivable
 *  from PATTERN_CATALOG, so it is not repeated per entry. RR null +
 *  rrReason stays unknown, never zero. */
export interface PatternEntrySlim {
  pattern: string;
  direction: "bullish" | "bearish" | "neutral";
  status5: PatternStatus5;
  quality: number;
  timeframe: string;
  rr: number | null;
  rrReason: string | null;
  distPct: number | null;
  trendGate: string | null;
  legacyState: string | null;
}

export function patternEntriesFor(symbol: string): PatternEntrySlim[] {
  const row = ROWS[symbol];
  if (!row) return [];
  const out: PatternEntrySlim[] = [];
  for (const tf of ["daily", "weekly", "monthly"] as const) {
    for (const p of row.timeframes[tf]) {
      out.push({
        pattern: p.pattern,
        direction: p.direction,
        status5: p.status5,
        quality: p.quality,
        timeframe: p.timeframe,
        rr: p.rr,
        rrReason: p.rrReason,
        distPct: p.distPct,
        trendGate: p.trendGate ?? null,
        legacyState: p.legacyState ?? null,
      });
    }
  }
  return out;
}
