import { describe, expect, test } from "bun:test";
import {
  PATTERN_CATALOG,
  PATTERN_SCAN_META,
  patternScan,
  patternSummaryFor,
  stockPatterns,
} from "./pattern-scan";

// Pattern Scan + RR (engine muse.pattern_engine.v1, asOf 2026-12-21).
// Descriptive geometry only: quality = geometric fit, RR = level
// arithmetic, neither is a probability or advice.
describe("pattern scan grid", () => {
  test("meta + catalog keeps mainstream zero-hit detectors", () => {
    expect(PATTERN_SCAN_META.asOf).toBe("2026-12-21");
    expect(PATTERN_SCAN_META.universeCount).toBe(518);
    expect(PATTERN_SCAN_META.stocksWithBestActive).toBe(489);
    const keys = PATTERN_CATALOG.map((c) => c.pattern);
    expect(keys).toContain("CUP_HANDLE");
    expect(keys).toContain("ISLAND_REVERSAL_TOP");
    expect(keys).toContain("SYMMETRIC_TRIANGLE_BULLISH");
    expect(keys).toContain("HORIZONTAL_SUPPORT");
    expect(keys).toContain("TL_RESISTANCE");
    expect(keys).toContain("BULL_PENNANT");
    expect(keys).toContain("DIAMOND_TOP");
    expect(keys).toContain("GARTLEY_BULLISH");
    expect(keys).toContain("WOLFE_WAVE_BEARISH");
    expect(keys).toContain("COMPLEX_HEAD_SHOULDERS");
    expect(keys.length).toBe(65);
  });

  test("daily all-status quality>=0 counts match engine totals", () => {
    const r = patternScan({ timeframe: "daily", status: "all", minQuality: 0, pattern: null });
    expect(r.unavailable).toBe(false);
    // Engine v4 daily signals total (old-pattern counts parity vs v3).
    expect(r.totalSignals).toBe(2597);
    const byKey = new Map(r.counts.map((c) => [c.pattern, c.count]));
    expect(byKey.get("CUP_HANDLE")).toBe(0);
    expect(byKey.get("ISLAND_REVERSAL_BOTTOM")).toBe(0);
    expect(byKey.get("HIGH_TIGHT_FLAG")).toBe(0);
    expect((byKey.get("DOUBLE_BOTTOM") ?? 0) > 0).toBe(true);
  });

  test("status + quality filters narrow counts and stock list", () => {
    const all = patternScan({ timeframe: "daily", status: "all", minQuality: 0, pattern: "DOUBLE_BOTTOM" });
    const forming80 = patternScan({ timeframe: "daily", status: "forming", minQuality: 80, pattern: "DOUBLE_BOTTOM" });
    expect(forming80.totalSignals).toBeLessThan(all.totalSignals);
    expect(forming80.stocks.length).toBeGreaterThan(0);
    for (const s of forming80.stocks) {
      expect(s.pattern).toBe("DOUBLE_BOTTOM");
      expect(s.status5).toBe("forming");
      expect(s.quality).toBeGreaterThanOrEqual(80);
    }
    const just = patternScan({ timeframe: "weekly", status: "just_breakout", minQuality: 50, pattern: null });
    expect(just.totalSignals).toBeGreaterThan(0);
    expect(just.totalSignals).toBeLessThanOrEqual(80);
  });

  test("1H/4H unavailable, zero counts, never fabricated", () => {
    for (const timeframe of ["1H", "4H"] as const) {
      const r = patternScan({ timeframe, status: "all", minQuality: 50, pattern: null });
      expect(r.unavailable).toBe(true);
      expect(r.totalSignals).toBe(0);
      expect(r.counts.every((c) => c.count === 0)).toBe(true);
      expect(r.stocks).toEqual([]);
    }
  });
});

describe("per-stock RR summary", () => {
  test("MMM best active is the confirmed ABCD (v4), best RR stays the forming double bottom at RR 1.0 by construction", () => {
    const s = patternSummaryFor("MMM");
    expect(s.unknownReason).toBeNull();
    expect(s.bestActive?.pattern).toBe("ABCD_BULLISH");
    expect(s.bestActive?.status5).toBe("confirmed");
    expect(s.bestActive?.rr).toBe(0.807);
    expect(s.bestActive?.entry).toBe(185.23);
    expect(s.bestActive?.stop).toBe(173.747);
    expect(s.bestActive?.target).toBe(194.5);
    expect(s.bestRr?.pattern).toBe("DOUBLE_BOTTOM");
    expect(s.bestRr?.rr).toBe(1);
  });

  test("NVDA has no active known-RR pattern: unknown with reason, not zero", () => {
    const s = patternSummaryFor("NVDA");
    expect(s.bestActive).toBeNull();
    expect(s.bestRr).toBeNull();
    expect(s.unknownReason).toBe("no_active_pattern_with_known_rr");
  });

  test("stock patterns carry unknown RR reasons per pattern", () => {
    const s = stockPatterns("MMM");
    const weekly = s.timeframes.weekly;
    expect(weekly.length).toBeGreaterThan(0);
    const unknown = weekly.find((p) => p.rr === null);
    expect(unknown?.rrReason).toBe("missing_target");
  });
});

describe("VCP grid reconciliation", () => {
  test("daily VCP contract 12 signals, display >=60 is 3, trend gate carried", () => {
    const all = patternScan({ timeframe: "daily", status: "all", minQuality: 0, pattern: "VCP" });
    expect(all.stocks.length).toBe(12);
    const disp = patternScan({ timeframe: "daily", status: "all", minQuality: 60, pattern: "VCP" });
    expect(disp.stocks.map((s) => s.symbol).sort()).toEqual(["FRT", "MCD", "MGM"]);
    expect(all.stocks.filter((s) => s.trendGate === "similar_not_uptrend").length).toBe(7);
    expect(all.stocks.filter((s) => s.legacyState === "similar_not_uptrend").length).toBe(4);
  });
});
