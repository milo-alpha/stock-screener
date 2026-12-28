// Ownership diagnostic (ownership_profile.v2) — display-only evidence
// blocks computed by the Python engine (commit 34ced43, R1-R8, run
// own-12393db3d59fd599) from the SEC Form 13F bulk data sets
// (period 2026-09-30 vs 2026-06-30, cutoff 2026-11-30), XBRL
// shares-outstanding denominators, N-PORT fund-series holdings,
// Form 4 insider transactions, full-universe DEF 14A dispositions
// and SC 13D/G 5%+ beneficial-ownership filings (separate lens,
// never summed with 13F).
// Embedded trimmed copy of
// ~/workspace/stock-screener/outputs/ownership-profile.json (repeated
// per-ticker basis strings hoisted to meta.basis, floats rounded;
// every block kept). Served lazily per symbol via getOwnership so
// getScan stays lean; opening a detail never triggers a fetch.
//
// DIAGNOSTIC ONLY: this never gates CAN SLIM I. Official I remains
// the enforced I v1 outcome (sec13f.ts, byte-unchanged by this
// feature). No composite score — concentration, QoQ cohort flow,
// 4-quarter holder trend, institutional %, mandate context, the
// N-PORT fund lens, insider cluster and DEF 14A group ownership are
// separate evidence blocks.
//
// Mandate context: still no coverage-mapped N-PORT evidence
// (nportEvidenceManagers = 0), so every 13F manager is
// mandate_unknown. The fund lens is a separate N-PORT series view
// whose buckets are index_tracking (explicit index in the series
// name only) vs unclassified — unclassified is never labelled
// active. The broad-book badge (>1500 distinct CUSIPs in the
// reported book) is a factual signature only and is NEVER labelled
// passive; likewise the narrow-book signature is never labelled
// active. Institutional (13F manager lens) and mutual-fund (N-PORT
// series lens) overlap and are non-additive — the same shares can
// appear in both, so the two lenses must never be summed
// (double-count guard: mandate buckets reconcile to total reported
// shares).
//
// Unknown is never coerced: ANT/MDLN/SYY/VYLR have no CUSIP/FIGI
// mapping. Strict institutional % needs an XBRL shares-outstanding
// fact on/before period end within 7 days (246 tickers); a separate
// labelled approximate % uses an 8–30 day fact (+16 tickers) and
// never replaces the strict figure. The remaining 252 stay null
// with the reason (nearestFact provenance shown, never used as the
// denominator). Reported shares over 100% of outstanding are
// flagged, never clamped. Quality finding v2 flags only material
// conflicts (20 tickers; legacy conflict flag retained for
// comparison, 498). Insider cluster signal is shadow-only; DEF 14A
// parsed for 32 pilot tickers, unknown with reason otherwise.
import ownershipData from "./ownership-data.json";

export interface OwnershipTopHolder {
  name: string;
  managerCik: number;
  shares: number;
  pctReported: number;
  pctOutstanding: number | null;
  broadBookBadge: boolean;
  mandateContext: string;
}

export interface OwnershipInsiderWindow {
  distinctOfficersDirectors: number;
  purchases: number;
  shares: number;
  value: number;
}

export interface OwnershipProfile {
  status: "known" | "unknown";
  reason: string | null;
  securityId: string | null;
  cusips: string[];
  flags: string[];
  concentration: {
    holderCount: number;
    totalReportedShares: number;
    top1PctReported: number;
    top5PctReported: number;
    top10PctReported: number;
    hhi: number;
    effectiveHolders: number;
    topHolders: OwnershipTopHolder[];
  } | null;
  changes: {
    panelManagers: number;
    panelHoldersPrior: number;
    panelHoldersCurrent: number;
    new: number;
    adding: number;
    trimming: number;
    exit: number;
    unchanged: number;
    newShares: number;
    addDeltaShares: number;
    trimDeltaShares: number;
    exitShares: number;
    unchangedShares: number;
    netDeltaShares: number;
    deadbandPct: number;
    conflictFlag: boolean;
    conflictEvidence: {
      upManagers: number;
      downManagers: number;
      activeChangers: number;
      minSideShare: number;
      countBalance: number;
      shareFlowBalance: number;
      directionDisagreement: boolean;
      rule: string;
    };
  } | null;
  denominator: {
    status: "known" | "unknown";
    sharesOutstanding: number | null;
    concept: string | null;
    taxonomy: string | null;
    periodEnd: string | null;
    filedAt: string | null;
    accession: string | null;
    form: string | null;
    approximate: boolean;
    ageDays: number | null;
    denominatorTier: string | null;
    reason: string | null;
    nearestFact: {
      taxonomy: string;
      concept: string;
      periodEnd: string;
      val: number;
      filedAt: string;
      note: string;
    } | null;
  } | null;
  institutionalPct: number | null;
  institutionalPctApprox: number | null;
  mandate: {
    buckets: Record<
      string,
      { managers: number; shares: number; pctReported: number }
    >;
    broadBookBadge: {
      managers: number;
      shares: number;
      pctReported: number;
      rule: string;
    };
    narrowBookSignature: {
      managers: number;
      shares: number;
      pctReported: number;
      rule: string;
    };
    doubleCountGuard: {
      bucketShares: number;
      totalReportedShares: number;
      reconciles: boolean;
    };
  } | null;
  trend4q: {
    status: string;
    holderCounts: number[];
    steps: number[];
    netChange: number;
    netChangePct: number | null;
    directionScore: number;
  } | null;
  fundLens: {
    status: string;
    seriesCount: number;
    periodEnd: string | null;
    byMandateBucket: Record<
      string,
      { series: number; shares: number; valueUsd: number }
    >;
    topSeries: {
      seriesId: string;
      seriesName: string;
      mandateBucket: string;
      shares: number;
      valueUsd: number;
    }[];
  } | null;
  insider: {
    status: string;
    reason: string | null;
    asOf: string | null;
    cluster30d: OwnershipInsiderWindow | null;
    clusterSignal: boolean | null;
    purchasesInWindow: number | null;
    salesInWindow: number | null;
    grid: Record<string, OwnershipInsiderWindow> | null;
    shadowOnly: boolean;
  } | null;
  def14a: {
    status: string;
    reason: string | null;
    groupShares: number | null;
    groupPct: number | null;
    filedDate: string | null;
    accession: string | null;
    ageDays: number | null;
    stale: boolean | null;
    headlineHidden: boolean | null;
  } | null;
  schedule13dg: {
    status: string;
    reason: string | null;
    filings: {
      form: string;
      accession: string;
      filedDate: string;
      percentOfClass: number | null;
      reportingPerson: string | null;
      parseStatus: string;
    }[];
  } | null;
  qualityFinding: {
    state: string;
    materialConflict: boolean;
    legacyConflictFlag: boolean | null;
    reasons: string[];
    minSideFlowPctReported: number | null;
  } | null;
}

export interface OwnershipMeta {
  version: string;
  runId: string;
  periodOfReport: string;
  priorPeriodOfReport: string;
  cutoffAt: string;
  universeCount: number;
  counts: {
    conflict: number;
    conflictLegacy: number;
    computed: number;
    institutionalPctKnown: number;
    denominatorUnknown: number;
    denominatorApprox8_30d: number;
    over100Pct: number;
    unknownNoCusip: number;
    trend4qKnown: number;
    fundLensKnown: number;
    insiderKnown: number;
    insiderCluster: number;
    def14aParsed: number;
    schedule13dgKnown: number;
    schedule13dgPctParsed: number;
  };
  mandateCrosswalk: {
    registrants: number;
    exactName: number;
    holdingsContainmentCandidate: number;
    unmapped: number;
    evidenceGenerated: number;
  };
  def14aDispositions: {
    parsed: number;
    unknown: number;
    noProxyFound: number;
  };
  comparablePanelManagers: number;
  mandateManagerCounts: Record<string, number>;
  nportEvidenceManagers: number;
  trendPeriods: string[];
  qualityAuditStatus: string;
  diagnosticOnly: true;
  gatesCanSlimI: false;
  note: string;
  basis: {
    concentration: string;
    changes: string;
    institutionalPct: string;
    mandate: string;
    trend4q: string;
    fundLens: string;
    insider: string;
    insiderRule: string;
    def14a: string;
    schedule13dg: string;
  };
}

interface OwnershipData {
  version: string;
  runId: string;
  periodOfReport: string;
  priorPeriodOfReport: string;
  cutoffAt: string;
  universeCount: number;
  counts: OwnershipMeta["counts"];
  comparablePanelManagers: number;
  mandateManagerCounts: Record<string, number>;
  nportEvidenceManagers: number;
  trendPeriods: string[];
  qualityAuditStatus: string;
  mandateCrosswalk: OwnershipMeta["mandateCrosswalk"];
  def14aDispositions: OwnershipMeta["def14aDispositions"];
  note: string;
  basis: OwnershipMeta["basis"];
  tickers: Record<string, Partial<OwnershipProfile> & { status: string }>;
}

const DATA = ownershipData as unknown as OwnershipData;

export const OWNERSHIP_META: OwnershipMeta = {
  version: DATA.version,
  runId: DATA.runId,
  periodOfReport: DATA.periodOfReport,
  priorPeriodOfReport: DATA.priorPeriodOfReport,
  cutoffAt: DATA.cutoffAt,
  universeCount: DATA.universeCount,
  counts: DATA.counts,
  comparablePanelManagers: DATA.comparablePanelManagers,
  mandateManagerCounts: DATA.mandateManagerCounts,
  nportEvidenceManagers: DATA.nportEvidenceManagers,
  trendPeriods: DATA.trendPeriods,
  qualityAuditStatus: DATA.qualityAuditStatus,
  mandateCrosswalk: DATA.mandateCrosswalk,
  def14aDispositions: DATA.def14aDispositions,
  diagnosticOnly: true,
  gatesCanSlimI: false,
  note: DATA.note,
  basis: DATA.basis,
};

export function ownershipFor(symbol: string): OwnershipProfile {
  const row = DATA.tickers[symbol];
  if (!row || row.status !== "known") {
    return {
      status: "unknown",
      reason: row?.reason ?? "no_cusip_figi_mapping",
      securityId: row?.securityId ?? null,
      cusips: row?.cusips ?? [],
      flags: [],
      concentration: null,
      changes: null,
      denominator: null,
      institutionalPct: null,
      institutionalPctApprox: null,
      mandate: null,
      trend4q: null,
      fundLens: null,
      insider: null,
      def14a: null,
      schedule13dg: null,
      qualityFinding: row?.qualityFinding
        ? {
            state: row.qualityFinding.state,
            materialConflict: row.qualityFinding.materialConflict,
            legacyConflictFlag: row.qualityFinding.legacyConflictFlag ?? null,
            reasons: row.qualityFinding.reasons,
            minSideFlowPctReported:
              row.qualityFinding.minSideFlowPctReported ?? null,
          }
        : null,
    };
  }
  const denominator = row.denominator
    ? { ...row.denominator, nearestFact: row.denominator.nearestFact ?? null }
    : null;
  const insider = row.insider
    ? {
        status: row.insider.status,
        reason: row.insider.reason ?? null,
        asOf: row.insider.asOf ?? null,
        cluster30d: row.insider.cluster30d ?? null,
        clusterSignal: row.insider.clusterSignal ?? null,
        purchasesInWindow: row.insider.purchasesInWindow ?? null,
        salesInWindow: row.insider.salesInWindow ?? null,
        grid: row.insider.grid ?? null,
        shadowOnly: row.insider.shadowOnly,
      }
    : null;
  return {
    status: "known",
    reason: null,
    securityId: row.securityId ?? null,
    cusips: row.cusips ?? [],
    flags: row.flags ?? [],
    concentration: row.concentration ?? null,
    changes: row.changes ?? null,
    denominator,
    institutionalPct: row.institutionalPct ?? null,
    institutionalPctApprox: row.institutionalPctApprox ?? null,
    mandate: row.mandate ?? null,
    trend4q: row.trend4q ?? null,
    fundLens: row.fundLens ?? null,
    insider,
    // Embedded export omits null fields on unknown rows; normalize to
    // explicit nulls (unknown stays unknown, never undefined).
    def14a: row.def14a
      ? {
          status: row.def14a.status,
          reason: row.def14a.reason ?? null,
          groupShares: row.def14a.groupShares ?? null,
          groupPct: row.def14a.groupPct ?? null,
          filedDate: row.def14a.filedDate ?? null,
          accession: row.def14a.accession ?? null,
          ageDays: row.def14a.ageDays ?? null,
          stale: row.def14a.stale ?? null,
          headlineHidden: row.def14a.headlineHidden ?? null,
        }
      : null,
    // FERG/GEV carry a NO-FILING placeholder row in the export;
    // never render it as a filing — surface the typed empty state.
    schedule13dg: row.schedule13dg
      ? (() => {
          const filings = row.schedule13dg.filings.filter(
            (f) => f.parseStatus !== "no_13dg_found",
          );
          return {
            status: row.schedule13dg.status,
            reason:
              row.schedule13dg.reason ??
              (filings.length === 0
                ? "no_13dg_found_in_subject_feed"
                : null),
            filings,
          };
        })()
      : null,
    qualityFinding: row.qualityFinding ?? null,
  };
}

export const OWNERSHIP_TICKERS = DATA.tickers;
