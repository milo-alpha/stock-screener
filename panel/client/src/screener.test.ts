// Logic tests for the Sol-plan hardening (run: bun test client/src/screener.test.ts).
// Covers normalization/availability on every ingestion shape, operationId
// ownership vs attribution, union injection, guarded revoke outcomes after
// stacking, card matching vs provenance, import capacity planning, and
// evaluator/preview parity with deterministic ordering.
import { describe, expect, test } from "bun:test";
import {
COND_BY_ID, OVERVIEW_SHORTCUTS, PRESETS, applyPreset, evalCondDetail,
evalConds, evaluateAnd, fourStateCounts, importPlan, injectConds,
overviewShortcutCount, runtimeAbsentOptions, whyMatched,
newOperationId, normalizeConds, normalizeValue, presetState,
previewCount, recordResolved, revokeApplication, sortedCondEntries,
type OverviewShortcut,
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
    patternScan: { bestActive: null, bestRr: null, unknownReason: "no_active_pattern_with_known_rr", entries: [] },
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
      chart_type: ["HIGH_TIGHT_FLAG"],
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
    expect(reasons["chart_type"]).toContain("未出現");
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

describe("overview shortcut tile counts vs injected filters", () => {
  const pat = (pattern: string | null, state: string) => ({
    close: 50,
    pat: { ...rows[0]!.pat, pattern, state },
  }) as Partial<Stock>;
  const pool: Stock[] = [
    // (close 50 vs default pivot 112 keeps non-pivot rows out of nearPivot)
    stock("MIN", 90, { close: 50,
      minervini: { status: "pass", passed: 8, rules: {} },
      canSlim: {
        ...rows[0]!.canSlim, status: "pass", group: "完整通過",
        rules: { C: "pass", A: "pass", L: "pass" },
      },
    }),
    // status pass but passed<8 (and vice versa below): tile must follow
    // the injected min_passed>=8, not the status field.
    stock("MIN2", 90, { close: 50, minervini: { status: "pass", passed: 7, rules: {} } }),
    stock("VCPW", 90, pat("VCP", "weak")),
    stock("VCPC", 90, pat("VCP", "confirmed")),
    stock("VCPX", 90, pat("VCP", "candidate")),
    stock("CUPC", 90, pat("CUP_HANDLE", "candidate")),
    stock("CUPX", 90, pat("CUP_HANDLE", "confirmed_breakout")),
    // pivot distance exactly 0 and exactly -3%: both inside [-3, 0].
    stock("PIV0", 90, {
      close: 112,
      canSlim: { ...rows[0]!.canSlim, evidence: { ...rows[0]!.canSlim.evidence, S: { pivot: 112, bt: false, bt1: false, volumeRatio: null } } },
    }),
    stock("PIV3", 90, {
      close: 97,
      canSlim: { ...rows[0]!.canSlim, evidence: { ...rows[0]!.canSlim.evidence, S: { pivot: 100, bt: false, bt1: false, volumeRatio: null } } },
    }),
    stock("NONE", 90, { close: 50 }),
  ];
  test("every tile count equals its injected-condition result", () => {
    const kinds = Object.keys(OVERVIEW_SHORTCUTS) as OverviewShortcut[];
    for (const kind of kinds) {
      const { conds, dropped } = normalizeConds(
        OVERVIEW_SHORTCUTS[kind].conds);
      // No tile condition may be silently dropped at ingestion (the old
      // CUP absent-option bug returned the whole pool).
      expect(dropped).toEqual([]);
      const injected = evalConds(pool, Object.fromEntries(
        Object.entries(conds).map(([id, value]) => [
          id, { value, source: "shortcut-overview" }])));
      expect(overviewShortcutCount(pool, kind)).toBe(injected.length);
    }
  });
  test("latent parity cases resolve to the injected semantics", () => {
    expect(overviewShortcutCount(pool, "minervini")).toBe(1);
    expect(overviewShortcutCount(pool, "canSlim")).toBe(1);
    // weak + confirmed raw states count (pat_state test normalizes them)
    expect(overviewShortcutCount(pool, "vcp")).toBe(3);
    // cup tile is candidates only, not every cup pattern
    expect(overviewShortcutCount(pool, "cup")).toBe(1);
    expect(overviewShortcutCount(pool, "nearPivot")).toBe(2);
    expect(overviewShortcutCount(pool, "cross")).toBe(1);
    expect(overviewShortcutCount(pool, "patternActive")).toBe(5);
  });
  test("cup with zero hits is 0, not the whole pool", () => {
    expect(overviewShortcutCount(rows, "cup")).toBe(0);
    const { conds } = normalizeConds({ pat_type: ["CUP"] });
    expect(conds["pat_type"]).toEqual(["CUP"]);
  });
});

describe("grouped same-instance pattern/candle matching", () => {
  const chartPat = (pattern: string, status: string, direction: string) => ({
    pattern, nameZh: pattern, direction, status, extended: false,
    statusLabel: status, pivot: null, neckline: null, invalidation: null,
    distPct: -1, target: null, label: null,
  }) as NonNullable<Stock["chartPat"]["primary"]>;
  const cross = stock("CROSS", 90, {
    chartPat: {
      status: "candidate",
      // Bull flag is only a candidate; the confirmed pattern is a
      // bearish double top. Cross-instance matching would pass
      // type=BULL_FLAG + status=confirmed + dir=bullish.
      primary: chartPat("DOUBLE_TOP", "confirmed", "bearish"),
      secondary: [chartPat("BULL_FLAG", "candidate", "bullish")],
      version: "v2",
    },
    candle: {
      ...rows[0]!.candle,
      signals: [
        { key: "hammer", nameZh: "錘頭", direction: "bullish", bias: "bullish",
          shortTrend: "up", macroTrend: "up", needsConfirm: false,
          barsAgo: 2, strength: 1, volumeConfirm: false, nearKeyLevel: false },
        { key: "doji", nameZh: "十字星", direction: "neutral", bias: "neutral",
          shortTrend: "down", macroTrend: "down", needsConfirm: true,
          barsAgo: 0, strength: 3, volumeConfirm: true, nearKeyLevel: true },
      ],
    },
  });
  const conds = (plain: Record<string, unknown>): CondState =>
    Object.fromEntries(Object.entries(plain).map(([id, value]) => [
      id, { value, source: "manual" }])) as CondState;

  test("chart type+status+direction must hold on one instance", () => {
    expect(evalConds([cross], conds({
      chart_type: ["BULL_FLAG"], chart_status: ["confirmed"],
      chart_dir: ["bullish"],
    }))).toHaveLength(0);
    expect(evalConds([cross], conds({
      chart_type: ["BULL_FLAG"], chart_status: ["candidate"],
      chart_dir: ["bullish"],
    }))).toHaveLength(1);
    expect(evalConds([cross], conds({
      chart_type: ["DOUBLE_TOP"], chart_status: ["confirmed"],
    }))).toHaveLength(1);
    // Single conditions keep any-instance semantics.
    expect(evalConds([cross], conds({ chart_status: ["confirmed"] })))
      .toHaveLength(1);
  });
  test("candle bias+strength+barsAgo must hold on one signal", () => {
    // Bullish hammer is 1-star 2-days-ago; 3-star today is neutral doji.
    expect(evalConds([cross], conds({
      candle_bias: ["bullish"], candle_strength: 3, candle_bars_ago: 0,
    }))).toHaveLength(0);
    expect(evalConds([cross], conds({
      candle_bias: ["bullish"], candle_strength: 1, candle_bars_ago: 2,
    }))).toHaveLength(1);
  });
  test("why-matched names the matched instance; cross-instance fail explains", () => {
    const ok = whyMatched(cross, conds({
      chart_type: ["BULL_FLAG"], chart_status: ["candidate"],
    }));
    expect(ok.every((d) => d.state === "pass")).toBe(true);
    expect(ok[0]!.observed).toContain("同一實例：BULL_FLAG");
    const bad = whyMatched(cross, conds({
      chart_type: ["BULL_FLAG"], chart_status: ["confirmed"],
    }));
    expect(bad.every((d) => d.state === "fail")).toBe(true);
    expect(bad[0]!.observed).toContain("無同一圖表形態實例同時符合全部條件");
    const counts = fourStateCounts([cross], conds({
      chart_type: ["BULL_FLAG"], chart_status: ["confirmed"],
    }));
    expect(counts).toMatchObject({ pass: 0, fail: 1, denominator: 1 });
  });
  test("trendline categories must hold on one line", () => {
    const s = stock("TL", 90, {
      structure: {
        ...rows[0]!.structure,
        trendlines: [
          { kind: "support", direction: "down", slopePctPer20: -2,
            projected: 100, distPct: -9 },
          { kind: "resistance", direction: "up", slopePctPer20: 2,
            projected: 111, distPct: 0.9 },
        ],
      },
    });
    expect(evalConds([s], conds({
      trendline: ["tl_support", "tl_up"],
    }))).toHaveLength(0);
    expect(evalConds([s], conds({
      trendline: ["tl_resistance", "tl_up", "tl_near"],
    }))).toHaveLength(1);
    expect(evalConds([s], conds({
      trendline: ["tl_support", "tl_resistance"],
    }))).toHaveLength(1);
  });
});

describe("Phase 6 unified pattern conditions (grouped, four-state)", () => {
  const entry = (over: Record<string, unknown>) => ({
    pattern: "DOUBLE_BOTTOM", direction: "bullish", status5: "forming",
    quality: 80, timeframe: "daily", rr: 1.5, rrReason: null,
    distPct: -2, ...over,
  }) as Stock["patternScan"]["entries"][number];
  const s = stock("PS", 90, {
    patternScan: {
      bestActive: null, bestRr: null, unknownReason: null,
      entries: [
        entry({}),
        // High quality/RR but weekly bearish confirmed: must not lend
        // quality/RR to the daily bullish forming double bottom.
        entry({ pattern: "DOUBLE_TOP", direction: "bearish",
          status5: "confirmed", quality: 95, timeframe: "weekly", rr: 3 }),
        entry({ pattern: "BULL_FLAG", status5: "confirmed",
          quality: 60, rr: null, rrReason: "missing_target" }),
      ],
    },
  });
  const conds = (plain: Record<string, unknown>): CondState =>
    Object.fromEntries(Object.entries(plain).map(([id, value]) => [
      id, { value, source: "manual" }])) as CondState;

  test("quality/RR/timeframe/status/direction same instance", () => {
    expect(evalConds([s], conds({
      ps_type: ["DOUBLE_BOTTOM"], ps_quality: 90,
    }))).toHaveLength(0);
    expect(evalConds([s], conds({
      ps_type: ["DOUBLE_BOTTOM"], ps_status: ["forming"],
      ps_direction: ["bullish"], ps_timeframe: ["daily"],
      ps_quality: 70, ps_rr: 1, ps_dist: [-5, 0],
    }))).toHaveLength(1);
    expect(evalConds([s], conds({
      ps_direction: ["bearish"], ps_timeframe: ["daily"],
    }))).toHaveLength(0);
  });
  test("RR unknown is 待補 in why-matched/counts, never pass or fail", () => {
    const c = conds({ ps_type: ["BULL_FLAG"], ps_rr: 1 });
    expect(evalConds([s], c)).toHaveLength(0);
    const w = whyMatched(s, c);
    expect(w.find((d) => d.id === "ps_rr")?.state).toBe("unknown");
    expect(w.find((d) => d.id === "ps_type")?.state).toBe("pass");
    expect(fourStateCounts([s], c))
      .toMatchObject({ pass: 0, fail: 0, unknown: 1, na: 0 });
  });
  test("no entries is na; why-matched names the instance", () => {
    const empty = rows[0]!;
    expect(whyMatched(empty, conds({ ps_quality: 70 }))[0]?.state)
      .toBe("na");
    const w = whyMatched(s, conds({
      ps_type: ["DOUBLE_BOTTOM"], ps_quality: 70,
    }));
    expect(w[0]!.observed).toContain("同一實例：雙底");
    expect(w[0]!.observed).toContain("質素80");
  });
});

describe("runtime absent options (phantom protection)", () => {
  test("absent derived from rows overrides static list", () => {
    const withCup = stock("CUPX", 90, {
      chartPat: {
        status: "candidate",
        primary: {
          pattern: "CUP_HANDLE_CHART", nameZh: "杯柄（圖表）",
          direction: "bullish", status: "candidate", extended: false,
          statusLabel: "候選", pivot: null, neckline: null,
          invalidation: null, distPct: -1, target: null, label: null,
        } as NonNullable<Stock["chartPat"]["primary"]>,
        secondary: [], version: "v2",
      },
    });
    const absent = runtimeAbsentOptions([withCup]);
    // Cup chart present in rows => selectable at runtime, even though
    // the static fallback lists it absent.
    expect(absent["chart_type"]).not.toContain("CUP_HANDLE_CHART");
    expect(absent["chart_type"]).toContain("BULL_FLAG");
    expect(normalizeConds(
      { chart_type: ["CUP_HANDLE_CHART"] }, absent).conds["chart_type"],
    ).toEqual(["CUP_HANDLE_CHART"]);
    // Without rows the static fallback still drops it as 未出現.
    expect(normalizeConds({ chart_type: ["CUP_HANDLE_CHART"] }).conds)
      .toEqual({});
    // Candle types absent from rows become 未出現 at runtime.
    expect(absent["candle_type"]).toContain("evening_star");
    expect(normalizeConds(
      { candle_type: ["evening_star"] }, absent).dropped[0]?.reason,
    ).toContain("未出現");
  });
  test("can_I not_applicable is na and never hits notfail", () => {
    const na = stock("NA", 90, {
      canSlim: { ...rows[0]!.canSlim, rules: { I: "not_applicable" } },
    });
    expect(evalCondDetail(na, "can_I", "pass").state).toBe("na");
    expect(evalConds([na], {
      can_I: { value: "notfail", source: "manual" },
    })).toHaveLength(0);
  });
});
