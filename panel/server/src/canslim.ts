// TS mirror of the engine CAN SLIM aggregation semantics
// (screener/rules.py aggregate/grouping/can_slim_label +
// screener/institutional.py evaluate_i). The panel recomputes I and
// the CAN SLIM status/group/label from embedded evidence, so the gate
// order and not_applicable handling must match the engine exactly:
//   - evaluate_i: out-of-scope -> not_applicable; eligibility
//     unestablishable / evidence problem / missing counts / cohort
//     resolution unavailable or <95% -> unknown (never coerced);
//     only then H1>=20 and gain>=max(5, ceil(5% H0)) decides pass/fail.
//   - aggregate: not_applicable is removed first; zero remaining ->
//     not_applicable; unknown is never removed.
// Field-rename semantics: the embedded snapshot camelizes engine keys,
// which renames S evidence pivot_H_t/B_t/B_t_1 to pivotHT/BT/BT1 and
// can drop null keys (C evidence {} / {end}, A evidence without cagr).
// normalizeCanSlimEvidence maps every spelling to the payload schema
// (pivot/bt/bt1, explicit nulls) so consumers never read a phantom
// field. Unknown stays unknown; nothing is fabricated.

export type RuleOutcome = "pass" | "fail" | "unknown" | "not_applicable";

export const I_MIN_MANAGERS = 20;

export function requiredGain(h0: number): number {
  // max(5, ceil(5% of H0)) in exact integer arithmetic (engine parity).
  return Math.max(5, -Math.floor((-h0 * 5) / 100));
}

export interface EvaluateIInput {
  h0: number | null;
  h1: number | null;
  cohortResolved: number | null;
  cohortReference: number | null;
  /** true = in scope, false = definitively out of scope (NA),
      null = eligibility unestablishable (unknown). */
  inScope?: boolean | null;
  /** Any unresolved evidence problem (mapping/quarantine/artifact). */
  evidenceReason?: string | null;
}

export function evaluateI(input: EvaluateIInput): {
  outcome: RuleOutcome;
  reason: string | null;
  delta: number | null;
  requiredGain: number | null;
} {
  const { h0, h1 } = input;
  const delta = h0 !== null && h1 !== null ? h1 - h0 : null;
  const gain = h0 !== null ? requiredGain(h0) : null;
  const base = { delta, requiredGain: gain };
  if (input.inScope === false) {
    return { ...base, outcome: "not_applicable", reason: "out_of_scope" };
  }
  if (input.inScope === null) {
    return { ...base, outcome: "unknown", reason: "eligibility_unestablishable" };
  }
  if (input.evidenceReason) {
    return { ...base, outcome: "unknown", reason: input.evidenceReason };
  }
  if (h0 === null || h1 === null || delta === null || gain === null) {
    return { ...base, outcome: "unknown", reason: "manager_counts_unavailable" };
  }
  const { cohortResolved, cohortReference } = input;
  if (
    cohortResolved === null || cohortReference === null ||
    cohortReference <= 0
  ) {
    return { ...base, outcome: "unknown", reason: "cohort_resolution_unavailable" };
  }
  // >=95% gate in integer arithmetic (engine: 100*resolved >= 95*ref).
  if (100 * cohortResolved < 95 * cohortReference) {
    return { ...base, outcome: "unknown", reason: "cohort_resolution_below_95pct" };
  }
  const passed = h1 >= I_MIN_MANAGERS && delta >= gain;
  return {
    ...base,
    outcome: passed ? "pass" : "fail",
    reason: passed
      ? null
      : h1 < I_MIN_MANAGERS
        ? "below_min_managers"
        : "broadening_below_threshold",
  };
}

export const CAN_SLIM_LETTERS = ["C", "A", "N", "S", "L", "I", "M"] as const;

/** Engine aggregate (ALL): NA removed first, zero remaining -> NA. */
export function aggregateOutcomes(states: RuleOutcome[]): RuleOutcome {
  const rest = states.filter((s) => s !== "not_applicable");
  if (rest.length === 0) return "not_applicable";
  if (rest.includes("fail")) return "fail";
  return rest.every((s) => s === "pass") ? "pass" : "unknown";
}

/** Engine grouping(): 完整通過 / 不符合 / 待補證據 (NA-aware). */
export function canSlimGroup(rules: Record<string, RuleOutcome>): string {
  const states = Object.values(rules).filter((s) => s !== "not_applicable");
  if (states.length > 0 && states.every((s) => s === "pass")) return "完整通過";
  if (states.includes("fail")) return "不符合";
  return "待補證據";
}

/** Engine can_slim_label(), recomputed so it never lags enforced I. */
export function canSlimLabel(rules: Record<string, RuleOutcome>): string {
  const states = Object.values(rules).filter((s) => s !== "not_applicable");
  if (states.length > 0 && states.every((s) => s === "pass")) return "完整通過";
  if (Object.values(rules).includes("fail")) return "不符合";
  const enabled = Object.entries(rules).filter(([k]) => k !== "I");
  if (enabled.every(([, v]) => v === "pass")) return "可評估項全通過；I 待補";
  const unknownKeys = Object.entries(rules)
    .filter(([, v]) => v === "unknown")
    .map(([k]) => k);
  return `待補證據：${unknownKeys.join("、")}`;
}

export function summarizeCanSlim(rules: Record<string, RuleOutcome>): {
  status: RuleOutcome;
  group: string;
  label: string;
} {
  return {
    status: aggregateOutcomes(CAN_SLIM_LETTERS.map((k) => rules[k] ?? "unknown")),
    group: canSlimGroup(rules),
    label: canSlimLabel(rules),
  };
}

type Obj = Record<string, unknown>;
const asObj = (v: unknown): Obj =>
  typeof v === "object" && v !== null ? (v as Obj) : {};
const numOrNull = (v: unknown): number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : null;
const boolOrNull = (v: unknown): boolean | null =>
  typeof v === "boolean" ? v : null;

function epsPoint(v: unknown): { end: string; val: number; filed: string } | null {
  const o = asObj(v);
  const val = numOrNull(o["val"]);
  if (val === null || typeof o["end"] !== "string") return null;
  return {
    end: o["end"],
    val,
    filed: typeof o["filed"] === "string" ? o["filed"] : "",
  };
}

export interface CanSlimEvidence {
  C: {
    current: { end: string; val: number; filed: string };
    prior: { end: string; val: number; filed: string };
  } | null;
  A: {
    annualEps: number[] | null;
    ends: string[] | null;
    cagr: number | null;
  } | null;
  S: {
    pivot: number | null;
    bt: boolean | null;
    bt1: boolean | null;
    volumeRatio: number | null;
  } | null;
}

/** Map embedded evidence (any rename spelling, dropped null keys) to
    the payload schema. Incomplete C/A/S blocks become null / explicit
    null fields — never a half-object a consumer can crash on. */
export function normalizeCanSlimEvidence(raw: unknown): CanSlimEvidence {
  const ev = asObj(raw);
  const cRaw = asObj(ev["C"]);
  const current = epsPoint(cRaw["current"]);
  const prior = epsPoint(cRaw["prior"]);
  const C = current && prior ? { current, prior } : null;

  const aRaw = ev["A"];
  let A: CanSlimEvidence["A"] = null;
  if (typeof aRaw === "object" && aRaw !== null) {
    const a = aRaw as Obj;
    const annualEps = Array.isArray(a["annualEps"])
      ? (a["annualEps"] as unknown[]).filter(
          (x): x is number => typeof x === "number" && Number.isFinite(x))
      : null;
    const ends = Array.isArray(a["ends"])
      ? (a["ends"] as unknown[]).filter((x): x is string => typeof x === "string")
      : null;
    A = {
      annualEps: annualEps && annualEps.length > 0 ? annualEps : null,
      ends: ends && ends.length > 0 ? ends : null,
      cagr: numOrNull(a["cagr"]),
    };
    if (A.annualEps === null && A.ends === null && A.cagr === null) A = null;
  }

  const sRaw = ev["S"];
  let S: CanSlimEvidence["S"] = null;
  if (typeof sRaw === "object" && sRaw !== null) {
    const s = sRaw as Obj;
    S = {
      // pivot_H_t camelizes to pivotHT in the embed; accept all.
      pivot: numOrNull(s["pivot"] ?? s["pivotHT"] ?? s["pivotHt"] ?? s["pivot_H_t"]),
      bt: boolOrNull(s["bt"] ?? s["BT"] ?? s["B_t"]),
      bt1: boolOrNull(s["bt1"] ?? s["BT1"] ?? s["B_t_1"]),
      volumeRatio: numOrNull(s["volumeRatio"] ?? s["volume_ratio"]),
    };
  }
  return { C, A, S };
}
