// Parity tests for the single pattern projection: tile/summary/grid/
// changes counts all derive from one signal list, tile counts equal
// their drilldown ids, and overview pattern tiles equal the
// condition sets they inject. Run: bun test client/src/pattern-projection.test.ts
import { describe, expect, test } from "bun:test";
import {
  canonicalChartStatus,
  canonicalPatState,
  countByCanonicalPatState,
  formatCount,
  isActivePatState,
  projectChanges,
  projectPatternGrid,
  projectPatternSignals,
  reconcileVcp,
  summarizePatterns,
  type ProjectionRow,
} from "./pattern-projection";
import {
  OVERVIEW_SHORTCUTS,
  evalConds,
  normalizeConds,
  type Stock,
} from "./screener";

const row = (
  symbol: string,
  extra: Partial<ProjectionRow> = {},
): ProjectionRow => ({
  symbol,
  rs: { rating: 90 },
  pat: { pattern: null, state: "no_setup" },
  chartPat: { primary: null, secondary: [] },
  candle: { signals: [] },
  patternScan: { entries: [] },
  ...extra,
});

const chart = (
  pattern: string,
  status: string,
  extended = false,
  direction = "bullish",
) => ({ pattern, status, extended, direction });

// Mixed spellings on purpose: engine "confirmed" / legacy "weak" /
// legacy panel "confirmed_breakout" must all land on the canonical
// engine vocabulary (counting contract) through one mapping.
const rows: ProjectionRow[] = [
  row("VCPC", { pat: { pattern: "VCP", state: "confirmed" } }),
  row("VCPW", { pat: { pattern: "VCP", state: "weak" } }),
  row("VCPX", {
    rs: { rating: 80 },
    pat: { pattern: "VCP", state: "candidate" },
    candle: {
      signals: [
        { key: "hammer", bias: "bullish", direction: "bullish" },
        { key: "doji", bias: "neutral", direction: "neutral" },
      ],
    },
  }),
  row("CUPC", { pat: { pattern: "CUP_HANDLE", state: "candidate" } }),
  row("CUPX", {
    pat: { pattern: "CUP_HANDLE", state: "confirmed_breakout" },
  }),
  row("SIM", {
    pat: { pattern: "VCP", state: "similar_not_uptrend" },
    patternScan: { entries: [
      { pattern: "VCP", direction: "bullish", status5: "forming", quality: 71, timeframe: "daily", rr: 1, trendGate: "similar_not_uptrend", legacyState: "similar_not_uptrend" },
    ] },
  }),
  row("INV", { pat: { pattern: "VCP", state: "invalidated" } }),
  row("INS", { pat: { pattern: null, state: "insufficient_data" } }),
  row("NONE", {
    chartPat: { primary: chart("DOUBLE_BOTTOM", "candidate"), secondary: [] },
    candle: {
      signals: [{ key: "shooting_star", bias: "bearish", direction: "bearish" }],
    },
    patternScan: {
      entries: [
        { pattern: "DOUBLE_BOTTOM", direction: "bullish", status5: "forming", quality: 80, timeframe: "daily", rr: 2 },
        { pattern: "DOUBLE_BOTTOM", direction: "bullish", status5: "forming", quality: 70, timeframe: "weekly", rr: 2 },
        { pattern: "BULL_FLAG", direction: "bullish", status5: "confirmed", quality: 90, timeframe: "daily", rr: null },
        { pattern: "BEAR_FLAG", direction: "bearish", status5: "expired", quality: 95, timeframe: "daily", rr: null },
      ],
    },
  }),
  row("EXT", {
    chartPat: {
      primary: chart("BULL_FLAG", "confirmed", true),
      secondary: [chart("DOUBLE_TOP", "confirmed", false, "bearish")],
    },
    patternScan: {
      entries: [
        { pattern: "DOUBLE_BOTTOM", direction: "bullish", status5: "just_breakout", quality: 60, timeframe: "daily", rr: 1.5 },
      ],
    },
  }),
  row("FRESH", {
    chartPat: { primary: chart("BULL_FLAG", "confirmed"), secondary: [] },
  }),
];
const signals = projectPatternSignals(rows);
const summary = summarizePatterns(signals);

describe("canonical status mapping (root-cause fix)", () => {
  test("legacy spellings map once to the canonical engine vocabulary", () => {
    expect(canonicalPatState("confirmed")).toBe("confirmed");
    expect(canonicalPatState("confirmed_breakout")).toBe("confirmed");
    expect(canonicalPatState("weak")).toBe("weak_breakout");
    expect(canonicalPatState("weak_breakout")).toBe("weak_breakout");
    expect(canonicalPatState("candidate")).toBe("candidate");
    expect(canonicalPatState(null)).toBe("no_setup");
    // Unknown future states pass through, never coerced.
    expect(canonicalPatState("brand_new_state")).toBe("brand_new_state");
    expect(isActivePatState("confirmed")).toBe(true);
    expect(isActivePatState("weak")).toBe(true);
    expect(isActivePatState("similar_not_uptrend")).toBe(false);
  });
  test("chart extended is canonical, split from fresh confirmed", () => {
    expect(canonicalChartStatus("confirmed", true)).toBe("extended");
    expect(canonicalChartStatus("confirmed", false)).toBe("confirmed");
    expect(canonicalChartStatus("candidate", true)).toBe("candidate");
  });
  test("raw-keyed event counts sum under the canonical state", () => {
    const byState = { candidate: 2, weak_breakout: 1, confirmed: 3, confirmed_breakout: 4 };
    expect(countByCanonicalPatState(byState, "confirmed")).toBe(7);
    expect(countByCanonicalPatState(byState, "weak_breakout")).toBe(1);
    expect(countByCanonicalPatState(undefined, "candidate")).toBe(0);
  });
  test("saved strategies carrying legacy spelling normalize to canonical", () => {
    const { conds, dropped } = normalizeConds({
      pat_state: ["confirmed_breakout", "weak"],
    });
    expect(dropped).toEqual([]);
    expect(conds["pat_state"]).toEqual(["weak_breakout", "confirmed"]);
  });
});

describe("overview tiles + summary from one signal list", () => {
  test("counts carry units and the ids behind them", () => {
    expect(summary.vcpActive).toEqual({
      count: 3, unit: "檔", ids: ["VCPC", "VCPW", "VCPX"],
    });
    expect(summary.cupCandidate.ids).toEqual(["CUPC"]);
    expect(summary.patternActive.count).toBe(5);
    expect(summary.confirmed.ids).toEqual(["VCPC", "CUPX"]);
    expect(summary.weak.ids).toEqual(["VCPW"]);
    expect(summary.similar.count).toBe(1);
    expect(summary.noSetup.ids).toEqual(["NONE", "EXT", "FRESH"]);
    expect(formatCount(summary.vcpActive)).toBe("3 檔");
    expect(formatCount(summary.candleSignals)).toBe("3 個訊號");
  });
  test("candle stocks （檔） and candle signals （訊號） are not conflated", () => {
    expect(summary.candleStocks).toEqual({
      count: 2, unit: "檔", ids: ["VCPX", "NONE"],
    });
    expect(summary.candleSignals.count).toBe(3);
    expect(summary.candleSignals.unit).toBe("訊號");
    expect(summary.bullCandleStocks.ids).toEqual(["VCPX"]);
    expect(summary.bearCandleStocks.ids).toEqual(["NONE"]);
  });
  test("chart primary counts split fresh confirmed from extended", () => {
    expect(summary.chartCandidate.ids).toEqual(["NONE"]);
    expect(summary.chartConfirmedFresh.ids).toEqual(["FRESH"]);
    expect(summary.chartExtended.ids).toEqual(["EXT"]);
    expect(summary.chartConfirmedInclExtended.count).toBe(2);
    // Secondary instances never leak into primary counts.
    expect(summary.chartConfirmedInclExtended.ids).not.toContain("EXT2");
  });
  test("pat counts partition the universe", () => {
    const pat = signals.filter((s) => s.source === "pat");
    expect(pat.length).toBe(rows.length);
    expect(new Set(pat.map((s) => s.symbol)).size).toBe(rows.length);
  });
});

describe("tile count = drilldown ids (injected conditions)", () => {
  // The drilldown for an overview tile is the screener result of the
  // conditions the tile injects; projection ids must match exactly,
  // including the latent engine-spelling rows above.
  const asStocks = rows as unknown as Stock[];
  const injectedIds = (kind: "vcp" | "cup" | "patternActive") => {
    const { conds, dropped } = normalizeConds(OVERVIEW_SHORTCUTS[kind].conds);
    expect(dropped).toEqual([]);
    return evalConds(
      asStocks,
      Object.fromEntries(
        Object.entries(conds).map(([id, value]) => [
          id,
          { value, source: "shortcut-overview" },
        ]),
      ),
    )
      .map((s) => s.symbol)
      .sort();
  };
  test("vcp / cup / patternActive tiles match their drilldowns", () => {
    expect([...summary.vcpActive.ids].sort()).toEqual(injectedIds("vcp"));
    expect([...summary.cupCandidate.ids].sort()).toEqual(injectedIds("cup"));
    expect([...summary.patternActive.ids].sort()).toEqual(
      injectedIds("patternActive"),
    );
  });
});

describe("Pattern Scan v4 grid from the same signal list", () => {
  const catalog = [
    { pattern: "DOUBLE_BOTTOM", nameZh: "雙底", direction: "bullish" },
    { pattern: "BULL_FLAG", nameZh: "牛旗", direction: "bullish" },
    { pattern: "BEAR_FLAG", nameZh: "熊旗", direction: "bearish" },
    { pattern: "CUP_HANDLE", nameZh: "杯柄", direction: "bullish" },
    { pattern: "VCP", nameZh: "VCP", direction: "bullish" },
  ];
  test("tile count equals drilldown signal ids; stocks are 檔", () => {
    const grid = projectPatternGrid(signals, catalog, {
      timeframe: "daily", status: "all", minQuality: 0,
      pattern: "DOUBLE_BOTTOM",
    });
    const tile = grid.tiles.find((t) => t.pattern === "DOUBLE_BOTTOM");
    expect(tile?.signals.count).toBe(2);
    expect(tile?.signals.unit).toBe("訊號");
    expect(tile?.stocks).toEqual({ count: 2, unit: "檔", ids: ["NONE", "EXT"] });
    expect(grid.drilldown?.signals.ids).toEqual(tile?.signals.ids);
    expect(grid.drilldown?.signals.count).toBe(tile?.signals.count);
    expect(grid.drilldown?.stocks.count).toBe(2);
    // Zero-hit catalog tiles stay visible at an honest zero.
    expect(grid.tiles.find((t) => t.pattern === "CUP_HANDLE")?.signals.count).toBe(0);
    // Total is the tile sum, in signals; stocks dedupe across tiles.
    expect(grid.totalSignals.count).toBe(5);
    expect(grid.totalStocks.count).toBe(3);
  });
  test("status/quality filters apply to tiles and drilldown alike", () => {
    const grid = projectPatternGrid(signals, catalog, {
      timeframe: "daily", status: "forming", minQuality: 0,
      pattern: "DOUBLE_BOTTOM",
    });
    expect(grid.totalSignals.count).toBe(2); // DOUBLE_BOTTOM + SIM VCP forming
    expect(grid.drilldown?.signals.count).toBe(1);
    const strict = projectPatternGrid(signals, catalog, {
      timeframe: "daily", status: "all", minQuality: 85, pattern: null,
    });
    expect(strict.totalSignals.count).toBe(2); // BULL_FLAG 90 + BEAR_FLAG 95
    expect(strict.drilldown).toBeNull();
  });
  test("1H/4H project to honest zero (no signals, nothing fabricated)", () => {
    const grid = projectPatternGrid(signals, catalog, {
      timeframe: "1H", status: "all", minQuality: 0, pattern: null,
    });
    expect(grid.totalSignals.count).toBe(0);
    expect(grid.tiles.every((t) => t.signals.count === 0)).toBe(true);
  });
  test("v4 signals are shadow; expired are quarantined, not active", () => {
    const v4 = signals.filter((s) => s.source === "pattern_scan_v4");
    expect(v4.every((s) => s.shadow)).toBe(true);
    expect(v4.every((s) => s.sourceVersion === "muse.chart_patterns.v4")).toBe(true);
    expect(signals.filter((s) => s.source === "pat")
      .every((s) => s.sourceVersion === "muse.patterns.v1")).toBe(true);
    expect(signals.filter((s) => s.source === "chart")
      .every((s) => s.sourceVersion === "muse.chart_patterns.v2")).toBe(true);
    const expired = v4.filter((s) => s.status === "expired");
    expect(expired.length).toBe(1);
    expect(expired[0]?.disposition).toBe("quarantined");
    expect(summary.v4Quarantined.count).toBe(1);
    expect(summary.v4Quarantined.unit).toBe("訊號");
    // Best-active eligibility: active status + known RR, distinct 檔.
    // NONE (forming, RR 2) and EXT (just_breakout, RR 1.5); the
    // confirmed BULL_FLAG has RR unknown and never counts as zero.
    expect(summary.v4StocksWithBestActive.ids).toEqual(["SIM", "NONE", "EXT"]);
    const grid = projectPatternGrid(signals, catalog, {
      timeframe: "daily", status: "forming", minQuality: 0, pattern: null,
    });
    // Quarantine count is reported even under an active status filter.
    expect(grid.quarantined.count).toBe(1);
  });
});

describe("changes counts from the same signal list", () => {
  test("current side derives from signals; transitions carry units", () => {
    const changes = {
      summary: {
        patActivePrev: 7, patActiveCurr: 5,
        chartPrimaryCandidatePrev: 3, chartPrimaryCandidateCurr: 1,
        chartPrimaryConfirmedPrev: 4, chartPrimaryConfirmedCurr: 2,
      },
      patActiveEntered: ["VCPX"],
      patActiveLeft: ["GONE"],
      patTransitions: [
        { symbol: "VCPX", from: [null, "no_setup"], to: ["VCP", "candidate"] },
        { symbol: "GONE", from: ["VCP", "candidate"], to: [null, "no_setup"] },
      ],
      chartTransitions: [{ symbol: "NONE" }, { symbol: "EXT" }],
      canSlimTransitions: {
        C: [{ symbol: "NONE" }],
        A: [{ symbol: "NONE" }, { symbol: "EXT" }],
      },
    };
    const p = projectChanges(changes, signals);
    // Derived current side equals the embedded summary curr values.
    expect(p.patActive.curr.count).toBe(changes.summary.patActiveCurr);
    expect(p.chartCandidate.curr.count).toBe(
      changes.summary.chartPrimaryCandidateCurr,
    );
    expect(p.chartConfirmed.curr.count).toBe(
      changes.summary.chartPrimaryConfirmedCurr,
    );
    expect(p.patActive.prev).toBe(7);
    expect(p.patActive.curr.unit).toBe("檔");
    expect(p.patActiveEntered).toEqual({ count: 1, unit: "檔", ids: ["VCPX"] });
    expect(p.patTransitions.count).toBe(2);
    expect(p.chartTransitions.count).toBe(2);
    // CAN SLIM transitions are (stock, letter) pairs: 項， not 檔.
    expect(p.canSlimTransitions).toEqual({
      count: 3, unit: "項", ids: ["NONE:C", "NONE:A", "EXT:A"],
    });
  });
});

describe("VCP reconciliation identities (all surfaces)", () => {
  const v = reconcileVcp(signals);
  test("active = candidate+weak+confirmed; allPat partitions", () => {
    expect(v.active.count).toBe(v.candidate.count + v.weak.count + v.confirmed.count);
    expect(v.allPat.count).toBe(v.active.count + v.similar.count + v.invalidated.count);
    expect(v.active.ids.sort()).toEqual([...summary.vcpActive.ids].sort());
  });
  test("grid VCP is shadow signals under threshold, trend gate carried", () => {
    expect(v.gridDailyContract.count).toBe(1);
    expect(v.gridDailyDisplay.count).toBe(1);
    expect(v.gridTrendGateFail.count).toBe(1);
    expect(v.gridDailyContract.unit).toBe("訊號");
  });
  test("summary pat cells partition the universe", () => {
    const cells = summary.vcpCandidate.count + summary.cupCandidate.count +
      summary.confirmed.count + summary.weak.count + summary.similar.count +
      summary.patInvalidated.count + summary.patExtended.count +
      summary.patInsufficient.count + summary.noSetup.count;
    // confirmed/weak include cup; vcpCandidate+cupCandidate+confirmed
    // double counts nothing: candidate cells are family-split.
    expect(cells).toBe(rows.length);
  });
});
