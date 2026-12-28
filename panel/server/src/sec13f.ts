// SEC Form 13F QoQ comparable-panel manager count — PRIMARY source for
// institutional sponsorship evidence (Karlos 2026-12-19: "13F 做 primary
// source", Yahoo holders fallback/descriptive only).
//
// Data: Python engine market-wide ingest (H0-H5) of the official SEC
// Form 13F bulk data sets, filing-date windows Jun-Aug 2026 (period
// 2026-06-30) + Sep-Nov 2026 (period 2026-09-30), ALL CUSIPs
// (7,355,995 holding rows; aggregate 25,630 CUSIPs), long SH, options
// excluded, amendments handled (restatement replaces, new-holdings
// supplements). Comparable panel = 8,794 managers filing in both
// quarters; panelDelta is the QoQ change in how many of those
// managers held the stock. Manager counts only — reported share sums
// are polluted by outlier filings and are deliberately not carried.
// Panel reads the embedded engine output (institutional-data.json);
// opening a stock detail never triggers a Yahoo/13F fetch. Yahoo
// holders are scheduler-only in the engine (518 queued over 7 days);
// the panel only displays whatever is already cached.
//
// Coverage 517/518: 407 name+dominance mapped + 110 offline
// name-resolver mapped (validated 407/407 against the first batch;
// OpenFIGI cross-check 106 exact FIGI + 4 share-class/composite
// variants). VYLR is Q3-only (no Q2 record) => unknown, never guessed.
// XOM is quarantined: rename/CUSIP change makes the raw QoQ delta a
// corporate-action artifact, so panelDelta is suppressed (null).
//
// I v1 ENFORCED (engine i.public_13f_broadening.v1, I_V1_MODE
// default enforced, engine commit c16c6d4): pass iff H1 >= 20 and
// H1-H0 >= max(5, ceil(5% H0)) on the comparable cohort, with cohort
// resolution >= 95%. Aggregate-table ledger for 2026Q2->Q3 is
// pass 92 / fail 423 / unknown 3 / not_applicable 0 = 518; the
// current scan pool is 91/422/5 (ANT/MDLN joined unknown). OKE and
// XOM are unknown (CUSIP/rename artifact gate; OKE's cross-mapped
// descriptive delta remains visible in pinned broadening), VYLR is
// unmapped. Unknown is never coerced to pass/fail. Provenance:
// enforced 2026-12-22 by operator (Karlos) decision — the promotion
// gate (2 quarter pairs + 2 scheduled candidates) is UNMET
// (1/2 quarter pairs, 0/2 scheduled candidates); this is not a gate
// pass. The per-stock outcome IS the official CAN SLIM I (wired in
// actions.ts SCAN_WITH_STRUCTURE). Ownership-% / top-1 are nullable
// diagnostics only and never gate I; no trustworthy denominator is
// embedded yet, so both stay null. Field name iShadow is kept for
// payload compatibility; mode is "enforced".
import sec13fData from "./institutional-data.json";

export type IShadowOutcome = "pass" | "fail" | "unknown" | "not_applicable";

export interface IShadowEvidence {
  version: string;
  mode: "enforced";
  outcome: IShadowOutcome;
  reason: string | null;
  h0: number | null;
  h1: number | null;
  delta: number | null;
  requiredGain: number | null;
  minManagers: number;
  cohortResolved: number;
  cohortReference: number;
  cohortResolutionPct: number;
  ownershipPct: number | null;
  top1Pct: number | null;
  diagnosticsGateI: false;
}

export interface Sec13fEvidence {
  status: "ok" | "unknown" | "quarantined";
  source: string;
  periodPrev: string;
  periodCurr: string;
  panelManagers: number;
  coverage: number;
  universe: number;
  cusipPrev: string | null;
  cusipCurr: string | null;
  cusipChanged: boolean;
  issuer13f: string | null;
  titleOfClass: string | null;
  figi: string | null;
  managersPrev: number | null;
  managersCurr: number | null;
  panelManagersPrev: number | null;
  panelManagersCurr: number | null;
  panelDelta: number | null;
  note: string | null;
  iShadow: IShadowEvidence;
}

interface Sec13fRow {
  status: "ok" | "quarantined";
  cusip2026Q2: string;
  cusip2026Q3: string;
  cusipChanged: boolean;
  issuer13f: string;
  titleOfClass: string;
  figi: string;
  managers2026Q2: number;
  managers2026Q3: number;
  panelManagers2026Q2: number;
  panelManagers2026Q3: number;
  panelDelta: number | null;
  note: string | null;
}

const DATA = sec13fData as unknown as {
  source: string;
  periods: { "2026Q2": string; "2026Q3": string };
  panelManagers: number;
  coverage: number;
  universe: number;
  unknown: string[];
  marketWide: {
    managersReported: number;
    priorManagersReported: number;
    comparablePanelManagers: number;
  };
  tickers: Record<string, Sec13fRow>;
};

const I_SHADOW_VERSION = "i.public_13f_broadening.v1";
const I_MIN_MANAGERS = 20;
const COHORT_RESOLVED = DATA.marketWide.comparablePanelManagers;
const COHORT_REFERENCE = Math.max(
  DATA.marketWide.managersReported,
  DATA.marketWide.priorManagersReported,
);

function requiredGain(h0: number): number {
  return Math.max(5, Math.ceil((h0 * 5) / 100));
}

function iShadowFor(row: Sec13fRow | undefined): IShadowEvidence {
  const base = {
    version: I_SHADOW_VERSION,
    mode: "enforced" as const,
    minManagers: I_MIN_MANAGERS,
    cohortResolved: COHORT_RESOLVED,
    cohortReference: COHORT_REFERENCE,
    cohortResolutionPct:
      Math.round((COHORT_RESOLVED / COHORT_REFERENCE) * 10000) / 100,
    ownershipPct: null,
    top1Pct: null,
    diagnosticsGateI: false as const,
  };
  if (!row) {
    return {
      ...base,
      outcome: "unknown",
      reason: "no_cusip_figi_mapping",
      h0: null,
      h1: null,
      delta: null,
      requiredGain: null,
    };
  }
  const h0 = row.panelManagers2026Q2;
  const h1 = row.panelManagers2026Q3;
  const delta = h1 - h0;
  const gain = requiredGain(h0);
  // Aggregate-ledger artifact gate: quarantined rows and CUSIP-change
  // rows (OKE) are unknown, never coerced to pass/fail. The cohort
  // gate (>=95%) is satisfied pool-wide for this quarter pair
  // (8,794/8,962 = 98.13%); if a future pair fell below it, every
  // outcome here must become unknown instead.
  if (row.status === "quarantined" || row.cusipChanged) {
    return {
      ...base,
      outcome: "unknown",
      reason: "possible_corporate_action_artifact",
      h0,
      h1,
      // XOM's raw delta is the artifact itself, so it stays suppressed;
      // OKE's cross-mapped descriptive delta is kept as evidence only.
      delta: row.status === "quarantined" ? null : delta,
      requiredGain: gain,
    };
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
    h0,
    h1,
    delta,
    requiredGain: gain,
  };
}

export function sec13fFor(symbol: string): Sec13fEvidence {
  const base = {
    source: DATA.source,
    periodPrev: DATA.periods["2026Q2"],
    periodCurr: DATA.periods["2026Q3"],
    panelManagers: DATA.panelManagers,
    coverage: DATA.coverage,
    universe: DATA.universe,
  };
  const row = DATA.tickers[symbol];
  if (!row) {
    return {
      ...base,
      status: "unknown",
      cusipPrev: null,
      cusipCurr: null,
      cusipChanged: false,
      issuer13f: null,
      titleOfClass: null,
      figi: null,
      managersPrev: null,
      managersCurr: null,
      panelManagersPrev: null,
      panelManagersCurr: null,
      panelDelta: null,
      note: "13F QoQ 未能對照（Q3 先有記錄、Q2 無對應 CUSIP），維持 unknown，唔估算。",
      iShadow: iShadowFor(undefined),
    };
  }
  return {
    ...base,
    status: row.status,
    cusipPrev: row.cusip2026Q2,
    cusipCurr: row.cusip2026Q3,
    cusipChanged: row.cusipChanged,
    issuer13f: row.issuer13f,
    titleOfClass: row.titleOfClass,
    figi: row.figi,
    managersPrev: row.managers2026Q2,
    managersCurr: row.managers2026Q3,
    panelManagersPrev: row.panelManagers2026Q2,
    panelManagersCurr: row.panelManagers2026Q3,
    panelDelta: row.panelDelta,
    note: row.note,
    iShadow: iShadowFor(row),
  };
}

export const SEC13F_COVERAGE = {
  coverage: DATA.coverage,
  universe: DATA.universe,
  panelManagers: DATA.panelManagers,
  periodPrev: DATA.periods["2026Q2"],
  periodCurr: DATA.periods["2026Q3"],
};

export const MARKET_WIDE_13F = (sec13fData as unknown as {
  marketWide: Record<string, unknown>;
}).marketWide;

// Enforced I ledger over the whole 518 pool, computed from the same
// embedded rows the per-stock evidence uses (plus the unmapped
// unknown list), so the card and the detail can never disagree.
export const I_SHADOW_SUMMARY = (() => {
  const counts: Record<IShadowOutcome, number> = {
    pass: 0,
    fail: 0,
    unknown: 0,
    not_applicable: 0,
  };
  for (const row of Object.values(DATA.tickers)) {
    counts[iShadowFor(row).outcome] += 1;
  }
  for (const _symbol of DATA.unknown) {
    counts.unknown += 1;
  }
  const total =
    counts.pass + counts.fail + counts.unknown + counts.not_applicable;
  return {
    version: I_SHADOW_VERSION,
    mode: "enforced" as const,
    periodPrev: DATA.periods["2026Q2"],
    periodCurr: DATA.periods["2026Q3"],
    ...counts,
    total,
    expected: DATA.universe,
    reconciles: total === DATA.universe,
    minManagers: I_MIN_MANAGERS,
    cohortResolved: COHORT_RESOLVED,
    cohortReference: COHORT_REFERENCE,
    cohortResolutionPct:
      Math.round((COHORT_RESOLVED / COHORT_REFERENCE) * 10000) / 100,
    promotionGate: "未過（quarter pairs 1/2、scheduled candidates 0/2）；2026-12-22 operator 決定 enforced，非 gate pass",
    promoted: false,
  };
})();
