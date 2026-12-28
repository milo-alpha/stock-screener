// Diagnostic summary block (2026-12-28, user: 做 1 + 2): conflict
// audit checkpoint + prospectus mandate pilot, embedded trimmed from
// engine outputs ~/workspace/stock-screener/outputs/
// conflict-audit-checkpoint.json (batch audit30-880cff087cbc) and
// prospectus-pilot.json. Served as a sibling field of
// getHoldersDistribution for the overview 機構持股報告 card only.
//
// SHADOW / DIAGNOSTIC ONLY: neither result gates CAN SLIM I, changes
// any screener row badge, preset, CSV/export field or live count, or
// infers a manager mandate. Official I remains the enforced I v1
// outcome (ledger counts in sec13f.ts I_SHADOW_SUMMARY), unchanged.
//
// 1) Conflict audit checkpoint: 30-case blinded batch from the frozen
// 120-case frame, labelled by two blinded AGENT reviewers (R1/R2) —
// NOT human adjudication; checkpoint, not validation. Agreement raw
// 1.00 / kappa 1.00 on comparability and finding, 0 disagreements.
// Final: comparable 21 / insufficient_evidence 9; finding
// material_contradiction 5, minor_discrepancy 12, no_contradiction 4,
// none (insufficient) 9. Weighted back to the 120 frame: precision
// 0.345 (tp 10 / fp 19), recall 1.00 (fn 0). Decision:
// revise_and_reshadow — the material-conflict flag over-flags, so it
// stays shadow/diagnostic until revised and re-shadowed.
//
// 2) Prospectus pilot: 10 series (5 suspected index + 5 suspected
// active), mandate evidence from prospectus language only, two
// signoffs each (S1/S2). Supported 9/10 (5 supported_index,
// 4 supported_active, 1 unclassified: New Perspective Fund — no
// explicit mandate language near series, correctly not labelled),
// gate >=8/10 supported PASSED. Pilot evidence only: no manager
// mandate is inferred and no active/passive label is applied
// pool-wide; expansion beyond the pilot is a separate decision.
//
// 3) Prospectus batch 2 (2026-12-28 expansion, user: 擴 prospectus
// batch): next 40 series after the pilot by direct-holdings
// contribution at 2026-09-30, queue frozen before reading any batch-2
// prospectus (suspected-index pool exhausted: 12 taken of 17 eligible
// against a 20 quota; 28 suspected active). FINAL supportedFinal
// 26/40 — two independent signoff reviewers agreed 40/40, so the
// panel labels it final (not pre-signoff). By suspicion:
// suspected index 10/12 supported (9 supported_index, 1
// supported_active, 2 unclassified); suspected active 16/28
// supported (16 supported_active, 12 unclassified). No aggregate
// gate for an expansion batch; per-series supportedFinal requires
// two distinct signoff reviewers agreeing with no dissent. Still
// diagnostic only: no manager mandate inferred, no pool-wide label.
export const DIAGNOSTIC_SUMMARY = {
  shadowOnly: true,
  gatesCanSlimI: false,
  conflictAudit: {
    batchId: "audit30-880cff087cbc",
    labelled: 30,
    frameSize: 120,
    reviewers: "blinded_agent",
    humanAdjudication: false,
    checkpointNotValidation: true,
    agreementRaw: 1.0,
    agreementKappa: 1.0,
    disagreements: 0,
    comparable: 21,
    insufficientEvidence: 9,
    materialContradiction: 5,
    minorDiscrepancy: 12,
    noContradiction: 4,
    precision: 0.345,
    recall: 1.0,
    weightedTp: 10,
    weightedFp: 19,
    weightedFn: 0,
    decision: "revise_and_reshadow",
  },
  prospectusPilot: {
    pilotSize: 10,
    suspectedIndex: 5,
    suspectedActive: 5,
    supported: 9,
    supportedIndex: 5,
    supportedActive: 4,
    unclassified: 1,
    unclassifiedSeries: "New Perspective Fund",
    gate: ">=8/10 supported after two signoffs",
    gateMet: true,
    observationPeriod: "2026-09-30",
    cutoff: "2026-11-30",
  },
  prospectusBatch2: {
    batchSize: 40,
    suspectedIndex: 12,
    suspectedActive: 28,
    supportedFinal: 26,
    finalSignoffPending: false,
    signoffReviewers: 2,
    signoffAgreement: 40,
    supportedIndexDisposition: 9,
    supportedActiveDisposition: 17,
    unclassified: 14,
    suspectedIndexSupportedFinal: 10,
    suspectedIndexUnclassified: 2,
    suspectedActiveSupportedFinal: 16,
    suspectedActiveUnclassified: 12,
    suspectedIndexEligiblePool: 17,
    suspectedIndexQuota: 20,
    queueFrozenBeforeReading: true,
    observationPeriod: "2026-09-30",
    cutoff: "2026-11-30",
  },
} as const;

export type DiagnosticSummary = typeof DIAGNOSTIC_SUMMARY;
