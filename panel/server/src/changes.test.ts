import { describe, expect, test } from "bun:test";
import { SCAN_CHANGES } from "./changes";

// Phase 5 what-changed embedding: 2026-12-17 -> 2026-12-21 engine
// scans (scripts/panel-reseed.py build_changes). Descriptive only.
describe("scan changes embedding", () => {
  test("prev/curr asOf and universe in/out", () => {
    expect(SCAN_CHANGES.prevAsOf).toBe("2026-12-17");
    expect(SCAN_CHANGES.currAsOf).toBe("2026-12-21");
    expect(SCAN_CHANGES.universeAdded).toEqual(["ANT", "MDLN"]);
    expect(SCAN_CHANGES.universeRemoved).toEqual(["ALNY", "CRWV"]);
    expect(SCAN_CHANGES.summary.universePrev).toBe(518);
    expect(SCAN_CHANGES.summary.universeCurr).toBe(518);
  });
  test("summary counts reconcile with transition lists", () => {
    const c = SCAN_CHANGES;
    expect(c.summary.minervini8Curr - c.summary.minervini8Prev)
      .toBe(c.minervini8Entered.length - c.minervini8Left.length);
    expect(c.summary.patActiveCurr - c.summary.patActivePrev)
      .toBe(c.patActiveEntered.length - c.patActiveLeft.length);
    // I is scan-time unknown in both scans: no I transitions diffed.
    expect(c.canSlimTransitions["I"]).toEqual([]);
    expect(c.rsMovers.length).toBeGreaterThan(0);
    expect(c.rsMovers[0]?.symbol).toBe("LRCX");
  });
});
