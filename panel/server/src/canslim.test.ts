import { describe, expect, test } from "bun:test";
import {
  aggregateOutcomes,
  canSlimGroup,
  canSlimLabel,
  evaluateI,
  normalizeCanSlimEvidence,
  requiredGain,
  summarizeCanSlim,
} from "./canslim";

// TS mirror of engine screener/institutional.py evaluate_i +
// screener/rules.py aggregate/grouping/can_slim_label.
describe("evaluateI cohort/NA gates (engine parity)", () => {
  const ok = {
    h0: 100, h1: 110, cohortResolved: 8794, cohortReference: 8962,
  };
  test("pass/fail thresholds after gates", () => {
    expect(evaluateI(ok)).toMatchObject({ outcome: "pass", reason: null });
    expect(evaluateI({ ...ok, h1: 103 })).toMatchObject({
      outcome: "fail", reason: "broadening_below_threshold",
    });
    expect(evaluateI({ ...ok, h0: 10, h1: 19 })).toMatchObject({
      outcome: "fail", reason: "below_min_managers",
    });
    expect(requiredGain(100)).toBe(5);
    expect(requiredGain(101)).toBe(6);
    expect(requiredGain(0)).toBe(5);
  });
  test("cohort below 95% is unknown, never pass/fail", () => {
    expect(evaluateI({ ...ok, cohortResolved: 8000 })).toMatchObject({
      outcome: "unknown", reason: "cohort_resolution_below_95pct",
    });
    // Exactly 95% passes the gate (integer arithmetic).
    expect(evaluateI({
      ...ok, cohortResolved: 95, cohortReference: 100,
    }).outcome).toBe("pass");
    expect(evaluateI({
      ...ok, cohortResolved: null,
    })).toMatchObject({
      outcome: "unknown", reason: "cohort_resolution_unavailable",
    });
    expect(evaluateI({
      ...ok, cohortReference: 0,
    }).reason).toBe("cohort_resolution_unavailable");
  });
  test("NA / eligibility / evidence gate order", () => {
    expect(evaluateI({ ...ok, inScope: false })).toMatchObject({
      outcome: "not_applicable", reason: "out_of_scope",
    });
    expect(evaluateI({ ...ok, inScope: null })).toMatchObject({
      outcome: "unknown", reason: "eligibility_unestablishable",
    });
    expect(evaluateI({
      ...ok, evidenceReason: "possible_corporate_action_artifact",
    })).toMatchObject({
      outcome: "unknown",
      reason: "possible_corporate_action_artifact",
    });
    expect(evaluateI({ ...ok, h0: null })).toMatchObject({
      outcome: "unknown", reason: "manager_counts_unavailable",
    });
    // NA wins over every other gate (engine order).
    expect(evaluateI({
      h0: null, h1: null, cohortResolved: null,
      cohortReference: null, inScope: false,
      evidenceReason: "x",
    }).outcome).toBe("not_applicable");
  });
});

describe("CAN SLIM aggregate/group/label NA semantics", () => {
  test("NA removed first; zero remaining is NA", () => {
    expect(aggregateOutcomes(["pass", "not_applicable"])).toBe("pass");
    expect(aggregateOutcomes(["not_applicable"])).toBe("not_applicable");
    expect(aggregateOutcomes(["unknown", "not_applicable"])).toBe("unknown");
    expect(aggregateOutcomes(["fail", "unknown"])).toBe("fail");
  });
  test("group/label follow enforced I incl. NA", () => {
    const allPass = {
      C: "pass", A: "pass", N: "pass", S: "pass",
      L: "pass", I: "not_applicable", M: "pass",
    } as const;
    expect(summarizeCanSlim({ ...allPass })).toEqual({
      status: "pass", group: "完整通過", label: "完整通過",
    });
    expect(canSlimGroup({ ...allPass, I: "unknown" })).toBe("待補證據");
    expect(canSlimLabel({ ...allPass, I: "unknown" }))
      .toBe("可評估項全通過；I 待補");
    expect(canSlimLabel({ ...allPass, C: "unknown", I: "unknown" }))
      .toBe("待補證據：C、I");
    expect(canSlimGroup({ ...allPass, M: "fail" })).toBe("不符合");
  });
});

describe("evidence field-rename normalization", () => {
  test("pivotHT/BT/BT1 rename to pivot/bt/bt1", () => {
    const ev = normalizeCanSlimEvidence({
      C: {
        current: { end: "2026-09-30", val: 2, filed: "2026-11-01" },
        prior: { end: "2025-09-30", val: 1, filed: "2025-11-01" },
      },
      A: { annualEps: [1, 2], ends: ["2024", "2025"] },
      S: { pivotHT: 193.95, close: 185.23, BT: false, BT1: true,
           sMode: "base_high", volumeRatio: null },
    });
    expect(ev.S).toEqual({
      pivot: 193.95, bt: false, bt1: true, volumeRatio: null,
    });
    expect(ev.A?.cagr).toBeNull();
    expect(ev.C?.current.val).toBe(2);
  });
  test("incomplete C/A blocks become null, never half-objects", () => {
    expect(normalizeCanSlimEvidence({ C: {}, A: { annualCount: 1 } }))
      .toEqual({ C: null, A: null, S: null });
    expect(normalizeCanSlimEvidence({ C: { end: "2026-09-30" } }).C)
      .toBeNull();
    expect(normalizeCanSlimEvidence(null))
      .toEqual({ C: null, A: null, S: null });
    // Already-renamed spelling passes through.
    expect(normalizeCanSlimEvidence({
      S: { pivot: 10, bt: true, bt1: false, volumeRatio: 1.5 },
    }).S).toEqual({ pivot: 10, bt: true, bt1: false, volumeRatio: 1.5 });
  });
});
