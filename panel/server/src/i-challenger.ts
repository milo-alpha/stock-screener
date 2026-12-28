// I challenger shadow + audit (display-only, expandable 13F detail).
// Engine run iv2chal-a1bb48b0ef2fddc1
// (~/workspace/stock-screener/outputs/i-challenger-shadow.json),
// embedded trimmed as i-challenger-data.json: latest-slice per-symbol
// rows (prior pair 2026-03-31->2026-06-30, latest pair
// 2026-06-30->2026-09-30) plus pool meta/audit counts. Served lazily
// as a sibling field of getOwnership; opening a detail never fetches.
//
// SHADOW / AUDIT ONLY: candidate
// i.broadening_latest_prior_positive.v2c (latest pair full v1
// broadening AND prior pair matched gain > 0) and frozen v2
// i.broadening_persistence.v2 (full broadening in both pairs) never
// gate CAN SLIM I, never appear as a screener row badge, preset
// condition or CSV/export field, and never change the live CAN SLIM
// count. Official I remains the enforced I v1 outcome (ledger
// counts in sec13f.ts I_SHADOW_SUMMARY, byte-unchanged by this feature).
//
// Latest slice: challenger pass 67 / fail 446 / unknown 5; frozen v2
// pass 40 / fail 473 / unknown 5. Audit: one-pair broadening fails
// 170 (117 prior-pass/latest-fail, 53 latest-pass/prior-fail);
// v1-pass -> v2-fail 52 (25 prior gain negative, 27 positive below
// the hurdle; challenger admits the 27, rejects the 25). Capped
// sensitivity grid {0,1,2,3,5}% pass 67/60/53/50/40, monotonic —
// preregistered diagnostic only, no cap may be cherry-picked for
// promotion. PIT limit: single aggregate cutoff 2026-11-30 for all
// periods; these are shadow diagnostic slices, NOT PIT evaluation
// pairs, and the motivating slice is development evidence. Panel is
// universe-scoped (managers holding any universe CUSIP in both
// periods), differing from the v1 market-wide comparable panel.
// Unknown is never coerced: ALNY/CRWV/OKE/SYY/VYLR are unknown in
// the shadow run (no pair counts); ANT/MDLN are not in the shadow
// universe at all and surface as unknown, never pass/fail.
import challengerData from "./i-challenger-data.json";

export type ChallengerOutcome = "pass" | "fail" | "unknown";

export interface ChallengerPair {
  from: string;
  to: string;
  holdersFrom: number | null;
  holdersTo: number | null;
  panelManagers: number | null;
  gain: number | null;
  requiredGain: number | null;
  broadening: boolean | null;
}

export interface ChallengerRow {
  status: "known" | "unknown";
  reason: string | null;
  v1: ChallengerOutcome;
  frozenV2: ChallengerOutcome;
  frozenV2Reason: string | null;
  challenger: ChallengerOutcome;
  challengerReason: string | null;
  priorGainSign: "positive" | "negative" | "zero" | null;
  pairs: ChallengerPair[];
  capped: { capPct: number; outcome: ChallengerOutcome }[];
}

export interface ChallengerMeta {
  runId: string;
  candidateId: string;
  frozenV2CandidateId: string;
  shadowOnly: true;
  gatesCanSlimI: false;
  enforced: false;
  promotionGateMet: false;
  scheduledCandidates: number;
  formula: string;
  sensitivityNote: string;
  inputs: string;
  panelScope: string;
  cutoffAt: string;
  pitLimit: string;
  pairs: [string, string][];
  v1Ledger: { pass: number; fail: number; unknown: number };
  challengerLedger: { pass: number; fail: number; unknown: number; total: number; reconciles: boolean };
  frozenV2Ledger: { pass: number; fail: number; unknown: number; total: number; reconciles: boolean };
  audit: {
    onePairTotal: number;
    priorPassLatestFail: number;
    latestPassPriorFail: number;
    v1PassV2FailTotal: number;
    v1PassV2FailPriorNegative: number;
    v1PassV2FailPriorPositive: number;
    challengerAdmits: number;
    challengerRejects: number;
  };
  sensitivityGrid: { capPct: number; pass: number; fail: number; unknown: number }[];
  sensitivityMonotonicPass: boolean;
}

interface RawRow {
  v1: ChallengerOutcome;
  v2: ChallengerOutcome;
  v2Reason: string | null;
  challenger: ChallengerOutcome;
  challengerReason: string | null;
  capped: Record<string, ChallengerOutcome>;
  pairCounts: ([number, number, number] | null)[];
}

interface RawData {
  meta: Omit<ChallengerMeta, "sensitivityGrid"> & {
    sensitivityGridCapsPct: number[];
    sensitivityGrid: { priorCapPct: number; pass: number; fail: number; unknown: number }[];
  };
  rows: Record<string, RawRow>;
}

const DATA = challengerData as unknown as RawData;

export const CHALLENGER_META: ChallengerMeta = {
  runId: DATA.meta.runId,
  candidateId: DATA.meta.candidateId,
  frozenV2CandidateId: DATA.meta.frozenV2CandidateId,
  shadowOnly: true,
  gatesCanSlimI: false,
  enforced: false,
  promotionGateMet: false,
  scheduledCandidates: DATA.meta.scheduledCandidates,
  formula: DATA.meta.formula,
  sensitivityNote: DATA.meta.sensitivityNote,
  inputs: DATA.meta.inputs,
  panelScope: DATA.meta.panelScope,
  cutoffAt: DATA.meta.cutoffAt,
  pitLimit: DATA.meta.pitLimit,
  pairs: DATA.meta.pairs,
  v1Ledger: DATA.meta.v1Ledger,
  // reconciles is computed, not trusted from the embed (the frozen-v2
  // ledger omits it; challenger ledger carries it).
  challengerLedger: {
    ...DATA.meta.challengerLedger,
    reconciles:
      DATA.meta.challengerLedger.pass + DATA.meta.challengerLedger.fail +
        DATA.meta.challengerLedger.unknown ===
      DATA.meta.challengerLedger.total,
  },
  frozenV2Ledger: {
    ...DATA.meta.frozenV2Ledger,
    reconciles:
      DATA.meta.frozenV2Ledger.pass + DATA.meta.frozenV2Ledger.fail +
        DATA.meta.frozenV2Ledger.unknown ===
      DATA.meta.frozenV2Ledger.total,
  },
  audit: DATA.meta.audit,
  sensitivityGrid: DATA.meta.sensitivityGrid.map((g) => ({
    capPct: g.priorCapPct,
    pass: g.pass,
    fail: g.fail,
    unknown: g.unknown,
  })),
  sensitivityMonotonicPass: DATA.meta.sensitivityMonotonicPass,
};

const CAPS = DATA.meta.sensitivityGridCapsPct;

function pairFor(index: number, counts: [number, number, number] | null): ChallengerPair {
  const dates = DATA.meta.pairs[index] ?? ["", ""];
  if (!counts) {
    return {
      from: dates[0],
      to: dates[1],
      holdersFrom: null,
      holdersTo: null,
      panelManagers: null,
      gain: null,
      requiredGain: null,
      broadening: null,
    };
  }
  const [holdersFrom, holdersTo, panelManagers] = counts;
  const gain = holdersTo - holdersFrom;
  const requiredGain = Math.max(5, Math.ceil(0.05 * holdersFrom));
  return {
    from: dates[0],
    to: dates[1],
    holdersFrom,
    holdersTo,
    panelManagers,
    gain,
    requiredGain,
    broadening: holdersTo >= 20 && gain >= requiredGain,
  };
}

export function challengerFor(symbol: string): ChallengerRow {
  const row = DATA.rows[symbol];
  if (!row) {
    // ANT/MDLN joined the scan pool after the shadow universe was
    // pinned; unknown, never coerced to pass/fail.
    return {
      status: "unknown",
      reason: "not_in_shadow_universe",
      v1: "unknown",
      frozenV2: "unknown",
      frozenV2Reason: "not_in_shadow_universe",
      challenger: "unknown",
      challengerReason: "not_in_shadow_universe",
      priorGainSign: null,
      pairs: [pairFor(0, null), pairFor(1, null)],
      capped: CAPS.map((capPct) => ({ capPct, outcome: "unknown" as const })),
    };
  }
  const pairs = [pairFor(0, row.pairCounts[0] ?? null), pairFor(1, row.pairCounts[1] ?? null)];
  const priorGain = pairs[0]?.gain ?? null;
  return {
    status: row.challenger === "unknown" ? "unknown" : "known",
    reason: row.challengerReason,
    v1: row.v1,
    frozenV2: row.v2,
    frozenV2Reason: row.v2Reason,
    challenger: row.challenger,
    challengerReason: row.challengerReason,
    priorGainSign:
      priorGain === null ? null : priorGain > 0 ? "positive" : priorGain < 0 ? "negative" : "zero",
    pairs,
    capped: CAPS.map((capPct) => ({
      capPct,
      outcome: row.capped[String(capPct)] ?? "unknown",
    })),
  };
}

export const CHALLENGER_ROWS = DATA.rows;
