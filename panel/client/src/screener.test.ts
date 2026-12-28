// Logic tests for the Sol-plan hardening (run: bun test client/src/screener.test.ts).
// Covers normalization/availability on every ingestion shape, operationId
// ownership vs attribution, union injection, guarded revoke outcomes after
// stacking, card matching vs provenance, import capacity planning, and
// evaluator/preview parity with deterministic ordering.
import { describe, expect, test } from "bun:test";
import {
COND_BY_ID, PRESETS, applyPreset, evalCondDetail, evalConds, evaluateAnd,
fourStateCounts, importPlan, injectConds, whyMatched,
newOperationId, normalizeConds, normalizeValue, presetState,
previewCount, recordResolved, revokeApplication, sortedCondEntries,
type CondState, type Stock,
} from "./screener";

function stock(symbol: string, rsRating: number | null, extra: Partial<Stock> = {}): Stock {
  return {
    symbol, name: symbol, sector: "Information Technology", indices: ["SPX"],
    spark20: [100, 110], hasChart: true, close: 110, lastBarDate: "2026-12-16",
    rs: rsRating === null ? null : { raw: 0, percentile: rsRating, rating: rsRating },
    rsExclusion: null, volumeRatio50: 1.5, dayChangePct: 1, gapPct: 0,
    rangePct: 2, dollarVolume: 600_000_000, finvizUrl: "",
    pat: {
      pattern: null, state: "no_setup", pivot: null, invalidation: null,
      distPct: null, confirmVolRatio: null, atr14: null, trendOk: null,
      contractions: [], triggeredAt: null, confirmedAt: null, version: "v2",
    },
    candle: {
      status: "none", signals: [], trendContext: null, shortTrend: null,
      macroTrend: "up", sma50: 100, version: "v2",
    },
    chartPat: { status: "none", primary: null, secondary: [], version: "v2" },
    structure: {
      version: "muse.structure.v1",
      sr: {
        zoneCount: 6,
        support: { low: 106, high: 108, mid: 107, distPct: -2.73, touches: 4 },
        resistance: { low: 118, high: 120, mid: 119, distPct: 8.18, touches: 3 },
        atPrice: null, maxTouches: 4,
      },
      trendlines: [{
        kind: "support", direction: "up", slopePctPer20: 2,
        projected: 108, distPct: -1.82,
      }],
      multipleTop: null,
      multipleBottom: { touches: 3, level: 100, distPct: -9.09, lastTouchBarsAgo: 5 },
      channel: null,
    },
    sModes: {
      base_high: { status: "fail", reason: null },
      pattern: { status: "fail", reason: null },
      recent_breakout: {
        status: "fail", reason: null,
        confirmedAgeTradingDays: null, confirmVolRatio: null,
      },
    },
    catalystProxy: { recent8k: false, latest: null, windowDays: 30 },
    minervini: { status: "fail", passed: 5, rules: {} },
    canSlim: {
      status: "unknown", group: "待補證據", rules: {}, reasons: {},
      evidence: {
        C: null, A: null,
        S: { pivot: 112, bt: false, bt1: false, volumeRatio: null },
      },
    },
    securityId: "SEC000001",
    pinned: {
      broadening: {
        outcome: "pass", value: 10, reason: null, panelPrior: 100,
        panelCurr: 110, panelManagers: 8794, managersCurr: 120,
        periodPrev: "2026-06-30", periodCurr: "2026-09-30",
      },
      form4: { outcome: "unknown", reason: "coverage_incomplete_absence_not_evidence" },
    },
    sec13f: {
      status: "ok", source: "SEC 13F", periodPrev: "2026-06-30",
      periodCurr: "2026-09-30", panelManagers: 8794, coverage: 517,
      universe: 518, cusipPrev: "000000000", cusipCurr: "000000000",
      cusipChanged: false, issuer13f: symbol, titleOfClass: "COM",
      figi: null, managersPrev: 110, managersCurr: 120,
      panelManagersPrev: 100, panelManagersCurr: 110, panelDelta: 10,
      note: null,
      iShadow: {
        version: "i.public_13f_broadening.v1", mode: "enforced",
        outcome: "pass", reason: null, h0: 100, h1: 110, delta: 10,
        requiredGain: 5, minManagers: 20, cohortResolved: 8794,
        cohortReference: 8962, cohortResolutionPct: 98.13,
        ownershipPct: null, top1Pct: null, diagnosticsGateI: false,
      },
    },
    patternScan: { bestActive: null, bestRr: null, unknownReason: "no_active_pattern_with_known_rr" },
    ...extra,
  } as Stock;
}
const rows = [stock("AAA", 90), stock("BBB", 80), stock("CCC", 70), stock("DDD", null)];
const leader = PRESETS.find((p) => p.id === "preset-leader") as (typeof PRESETS)[number];
const earnings = PRESETS.find((p) => p.id === "preset-earnings") as (typeof PRESETS)[number];

describe("Task1 normalization / availability", () => {
  test("drops unknown, 未匯出, 未出現 and disabled values with reasons", () => {
    const { conds, dropped } = normalizeConds({
      nope: 1,
      cup_depth: 20,
      pat_type: ["CUP"],
      can_I: "pass",
      can_N: "pass",
      rs_rating: 80,
    });
    // can_N pass is selectable in phase3e (ANET passes via 252-day high);
    // can_I pass is selectable since I was enforced 2026-12-22
    // (operator decision, promotion gate unmet).
    expect(Object.keys(conds)).toEqual(["rs_rating", "can_N", "can_I"]);
    const reasons = Object.fromEntries(dropped.map((d) => [d.condId, d.reason]));
    expect(reasons["nope"]).toContain("未知");
    expect(reasons["cup_depth"]).toContain("未匯出");
    expect(reasons["pat_type"]).toContain("未出現");
    expect(reasons["can_I"]).toBeUndefined();
    expect(reasons["can_N"]).toBeUndefined();
  });
  test("official can_I is enabled and agrees with i_shadow provenance condition", () => {
    const { conds, dropped } = normalizeConds({
      i_shadow: ["pass"],
      can_I: "pass",
    });
    expect(conds["i_shadow"]).toEqual(["pass"]);
    expect(conds["can_I"]).toBe("pass");
    expect(dropped.find((d) => d.condId === "can_I")).toBeUndefined();
    // Enforced I pass hits both conditions; unknown is 待補 (not fail)
    // under a pass filter, and hits an explicit unknown selection.
    const base = rows[0] as Stock;
    const passStock = stock("AAA", 90, {
      canSlim: { ...base.canSlim, rules: { I: "pass" } },
    });
    expect(evalCondDetail(passStock, "i_shadow", ["pass"]).state).toBe("pass");
    expect(evalCondDetail(passStock, "can_I", "pass").state).toBe("pass");
    const unknownStock = stock("ZZZ", 90, {
      sec13f: {
        ...passStock.sec13f,
        iShadow: {
          ...passStock.sec13f.iShadow,
          outcome: "unknown",
          reason: "possible_corporate_action_artifact",
          delta: null,
        },
      },
    });
    expect(evalCondDetail(unknownStock, "i_shadow", ["pass"]).state).toBe("unknown");
    expect(evalCondDetail(unknownStock, "i_shadow", ["unknown"]).state).toBe("pass");
    // can_I mirrors it: unknown evidence is 待補 under pass, hits unknown.
    expect(evalCondDetail(unknownStock, "can_I", "pass").state).toBe("unknown");
    expect(evalCondDetail(unknownStock, "can_I", "unknown").state).toBe("pass");
    expect(evalConds([passStock, unknownStock], {
      can_I: { value: "pass", source: "manual" },
    })).toHaveLength(1);
    expect(evalConds([passStock, unknownStock], {
      i_shadow: { value: ["pass"], source: "manual" },
    })).toHaveLength(1);
  });
  test("candle dark_cloud key matches engine; legacy alias normalizes", () => {
    expect(
      normalizeValue(COND_BY_ID.get("candle_type")!, ["dark_cloud_cover", "three_white_soldiers"]).value,
    ).toEqual(["dark_cloud", "three_white_soldiers"]);
  });
  test("clamps numbers, orders ranges, dedupes/sorts multi deterministically", () => {
    expect(normalizeValue(COND_BY_ID.get("rs_rating")!, 500).value).toBe(99);
    expect(normalizeValue(COND_BY_ID.get("pivot_dist50")!, [0, -3]).value).toEqual([-3, 0]);
    expect(normalizeValue(COND_BY_ID.get("sector")!, ["Energy", "Information Technology", "Energy"]).value)
      .toEqual(["Information Technology", "Energy"]);
    expect(normalizeValue(COND_BY_ID.get("min_passed")!, 7.6).value).toBe(8);
  });
  test("unavailable condition never silently zeroes the evaluator", () => {
    const conds: CondState = { cup_depth: { value: 20, source: "manual" } };
    expect(evalConds(rows, conds)).toHaveLength(rows.length);
  });
});

describe("Task2/3/5 union inject, ownership, stacking revoke", () => {
  test("union retains manual, conflict latest wins, matched keeps provenance", () => {
    const manual: CondState = {
      vol_ratio: { value: 2, source: "manual", operationId: "manual-1" },
      min_passed: { value: 8, source: "manual", operationId: "manual-2" },
    };
    const { next, record } = applyPreset(manual, leader);
    expect(next["vol_ratio"]?.value).toBe(2);
    expect(next["rs_rating"]?.source).toBe("preset-leader");
    expect(record.matched).toEqual(["min_passed"]);
    expect(next["min_passed"]?.source).toBe("manual");
    expect(next["rs_rating"]?.operationId).toBe(record.operationId);
  });
  test("revoke after stacking restores the earlier preset, then it can revoke", () => {
    const a = applyPreset({}, leader); // rs 85
    const b = applyPreset(a.next, earnings); // rs 80 conflict + can_C/A
    expect(b.next["rs_rating"]?.value).toBe(80);
    const undoB = revokeApplication(b.next, b.record);
    expect(undoB.outcomes["rs_rating"]).toBe("restored");
    expect(undoB.next["rs_rating"]?.value).toBe(85);
    expect(undoB.next["rs_rating"]?.operationId).toBe(a.record.operationId);
    expect(undoB.next["can_C"]).toBeUndefined();
    const undoA = revokeApplication(undoB.next, a.record);
    expect(undoA.outcomes["rs_rating"]).toBe("removed");
    expect(undoA.next["rs_rating"]).toBeUndefined();
    expect(recordResolved(undoA.record)).toBe(true);
  });
  test("revoking the earlier application while superseded reports honestly", () => {
    const a = applyPreset({}, leader);
    const b = applyPreset(a.next, earnings);
    const undoA = revokeApplication(b.next, a.record);
    expect(undoA.outcomes["rs_rating"]).toBe("skipped-superseded");
    expect(undoA.next["rs_rating"]?.value).toBe(80);
  });
  test("manual commit takes ownership even at the same value", () => {
    const a = applyPreset({}, leader);
    const manual: CondState = {
      ...a.next,
      rs_rating: { value: 85, source: "manual", operationId: newOperationId("manual") },
    };
    const undo = revokeApplication(manual, a.record);
    expect(undo.outcomes["rs_rating"]).toBe("skipped-manual");
    expect(undo.next["rs_rating"]?.value).toBe(85);
  });
  test("shortcut-style injection is union, not replace", () => {
    const before: CondState = {
      rs_rating: { value: 85, source: "manual", operationId: "m" },
    };
    const { next, record } = injectConds(before, { sector: ["Energy"] },
      { id: "shortcut-sector", name: "行業捷徑：能源" });
    expect(Object.keys(next).sort()).toEqual(["rs_rating", "sector"]);
    expect(record.added).toEqual(["sector"]);
  });
});

describe("Task4/8 outcomes and card state", () => {
  test("already-removed is reported, never 已還原", () => {
    const a = applyPreset({}, leader);
    const undo = revokeApplication({}, a.record);
    expect(undo.outcomes["rs_rating"]).toBe("already-removed");
  });
  test("matching without provenance is 已符合, not 已套用", () => {
    const manual: CondState = {
      rs_rating: { value: 85, source: "manual" },
      min_passed: { value: 8, source: "manual" },
    };
    expect(presetState(manual, leader)).toBe("matching");
    const applied = applyPreset({}, leader).next;
    expect(presetState(applied, leader)).toBe("applied");
    const overwritten = applyPreset(applied, earnings).next;
    expect(presetState(overwritten, leader)).toBe("partial");
  });
});

describe("Task7 import capacity", () => {
  test("overflow is explicit", () => {
    expect(importPlan(10, 5)).toEqual({ capacity: 2, overflow: 3, fits: false });
    expect(importPlan(12, 1)).toEqual({ capacity: 0, overflow: 1, fits: false });
    expect(importPlan(0, 12).fits).toBe(true);
  });
});

describe("Task9/10 deterministic ordering and preview parity", () => {
  test("chip order follows the registry regardless of insertion order", () => {
    const conds: CondState = {
      sector: { value: ["Energy"], source: "manual" },
      rs_rating: { value: 80, source: "manual" },
      can_C: { value: "pass", source: "manual" },
    };
    expect(sortedCondEntries(conds).map(([id]) => id))
      .toEqual(["rs_rating", "can_C", "sector"]);
  });
  test("preview count equals applied evaluator count for every preset cond", () => {
    for (const preset of PRESETS) {
      const { conds } = normalizeConds(preset.conds);
      for (const [id, value] of Object.entries(conds)) {
        const preview = previewCount(rows, {}, id, value);
        const applied = evalConds(rows, {
          [id]: { value, source: "manual" },
        }).length;
        expect(preview).toBe(applied);
      }
    }
  });
  test("evaluator is deterministic across runs", () => {
    const conds: CondState = { rs_rating: { value: 75, source: "manual" } };
    const first = evalConds(rows, conds).map((r) => r.symbol);
    const second = evalConds(rows, conds).map((r) => r.symbol);
    expect(first).toEqual(["AAA", "BBB"]);
    expect(second).toEqual(first);
  });
});

describe("v2.1 four-state evaluator / why-matched / counts", () => {
  test("AND truth table mirrors engine core", () => {
    expect(evaluateAnd([{ state: "pass" }, { state: "na" }])).toBe("na");
    expect(evaluateAnd([{ state: "pass" }, { state: "na", required: false }])).toBe("pass");
    expect(evaluateAnd([{ state: "fail" }, { state: "unknown" }])).toBe("fail");
    expect(evaluateAnd([{ state: "pass" }, { state: "unknown" }])).toBe("unknown");
    expect(evaluateAnd([])).toBe("na");
  });
  test("missing numeric data is unknown, never a silent pass", () => {
    const d = evalCondDetail(rows[3]!, "rs_rating", 80); // DDD rs null
    expect(d.state).toBe("unknown");
    expect(d.observed).toContain("待補");
    expect(evalCondDetail(rows[0]!, "rs_rating", 80).state).toBe("pass");
    expect(evalCondDetail(rows[2]!, "rs_rating", 80).state).toBe("fail");
  });
  test("absent structure is na; unexported condition is na", () => {
    expect(evalCondDetail(rows[0]!, "chart_type", ["BULL_FLAG"]).state).toBe("na");
    expect(evalCondDetail(rows[0]!, "cup_depth", 20).state).toBe("na");
    expect(evalCondDetail(rows[0]!, "candle_bias", ["bullish"]).state).toBe("na");
  });
  test("counts sum to denominator and pass equals evaluator result", () => {
    const conds: CondState = {
      rs_rating: { value: 75, source: "manual" },
      can_I: { value: "notfail", source: "manual" },
    };
    const c = fourStateCounts(rows, conds);
    expect(c.denominator).toBe(rows.length);
    expect(c.pass + c.fail + c.unknown + c.na).toBe(c.denominator);
    expect(c.pass).toBe(evalConds(rows, conds).length);
    expect(c.unknown).toBe(1); // DDD: RS missing
  });
  test("why-matched carries state, observed and threshold per condition", () => {
    const conds: CondState = {
      rs_rating: { value: 80, source: "preset-leader", sourceName: "領漲強勢主升" },
      sector: { value: ["Information Technology"], source: "manual" },
    };
    const w = whyMatched(rows[0]!, conds);
    expect(w.map((x) => x.id)).toEqual(["rs_rating", "sector"]);
    expect(w[0]).toMatchObject({ state: "pass", observed: "90", source: "領漲強勢主升" });
    expect(w[0]!.threshold).toContain("80");
    expect(w[1]!.observed).toBe("資訊科技");
  });
});

describe("structure conditions (S/R, TL, Multiple, Channel)", () => {
  test("sr_zone/trendline are un-greyed and normalize", () => {
    const { conds, dropped } = normalizeConds({
      sr_zone: ["near_support"],
      trendline: ["tl_support"],
      multiple_pattern: ["multiple_bottom"],
    });
    expect(Object.keys(conds).sort()).toEqual(
      ["multiple_pattern", "sr_zone", "trendline"]);
    expect(dropped).toEqual([]);
    expect(COND_BY_ID.get("sr_zone")?.available).toBe(true);
    expect(COND_BY_ID.get("trendline")?.available).toBe(true);
  });
  test("evaluator matches structure evidence", () => {
    const conds: CondState = {
      sr_zone: { value: ["near_support", "many_touches"], source: "manual" },
      trendline: { value: ["tl_support", "tl_up"], source: "manual" },
      multiple_pattern: { value: ["multiple_bottom"], source: "manual" },
      sr_touches: { value: 4, source: "manual" },
    };
    expect(evalConds(rows, conds)).toHaveLength(rows.length);
    expect(evalCondDetail(rows[0]!, "multiple_pattern", ["multiple_top"]).state)
      .toBe("fail");
    expect(evalCondDetail(rows[0]!, "sr_zone", ["near_resistance"]).state)
      .toBe("fail");
  });
  test("absent channel/trendline is na, not fail", () => {
    expect(evalCondDetail(rows[0]!, "channel_dir", ["up"]).state).toBe("na");
    const noTl = stock("EEE", 90, {
      structure: {
        ...rows[0]!.structure, trendlines: [],
        sr: { ...rows[0]!.structure.sr, support: null },
      },
    });
    expect(evalCondDetail(noTl, "trendline", ["tl_support"]).state).toBe("na");
    expect(evalCondDetail(noTl, "sr_support_dist", [-3, 0]).state).toBe("na");
    const chan = stock("FFF", 90, {
      structure: {
        ...rows[0]!.structure,
        channel: { direction: "down", slopePctPer20: -2.5 },
      },
    });
    expect(evalCondDetail(chan, "channel_dir", ["down"]).state).toBe("pass");
    expect(evalCondDetail(chan, "channel_dir", ["down"]).observed)
      .toContain("Channel Down");
  });
});
