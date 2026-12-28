import { describe, expect, test } from "bun:test";
import { DIAGNOSTIC_SUMMARY } from "./diagnostic-summary";

// Diagnostic summary (做 1 + 2): conflict audit checkpoint +
// prospectus pilot. Shadow/diagnostic only — never gates I.
describe("diagnostic summary (shadow/diagnostic only)", () => {
  test("never gates CAN SLIM I", () => {
    expect(DIAGNOSTIC_SUMMARY.shadowOnly).toBe(true);
    expect(DIAGNOSTIC_SUMMARY.gatesCanSlimI).toBe(false);
  });

  test("conflict audit checkpoint: agent reviewers, precision/recall, decision", () => {
    const c = DIAGNOSTIC_SUMMARY.conflictAudit;
    expect(c.batchId).toBe("audit30-880cff087cbc");
    expect(c.labelled).toBe(30);
    expect(c.frameSize).toBe(120);
    expect(c.reviewers).toBe("blinded_agent");
    expect(c.humanAdjudication).toBe(false);
    expect(c.checkpointNotValidation).toBe(true);
    expect(c.comparable + c.insufficientEvidence).toBe(30);
    expect(
      c.materialContradiction +
        c.minorDiscrepancy +
        c.noContradiction +
        c.insufficientEvidence,
    ).toBe(30);
    expect(c.precision).toBeCloseTo(10 / 29, 3);
    expect(c.recall).toBe(1.0);
    expect(c.weightedFn).toBe(0);
    expect(c.decision).toBe("revise_and_reshadow");
  });

  test("prospectus pilot: 9/10 supported, gate passed, 1 unclassified", () => {
    const p = DIAGNOSTIC_SUMMARY.prospectusPilot;
    expect(p.pilotSize).toBe(10);
    expect(p.supported).toBe(9);
    expect(p.supportedIndex + p.supportedActive).toBe(p.supported);
    expect(p.supported + p.unclassified).toBe(p.pilotSize);
    expect(p.gateMet).toBe(true);
  });

  test("prospectus batch2: supportedFinal 26/40 final, signoff agreed 40/40", () => {
    const b = DIAGNOSTIC_SUMMARY.prospectusBatch2;
    expect(b.batchSize).toBe(40);
    expect(b.suspectedIndex + b.suspectedActive).toBe(40);
    expect(b.supportedFinal).toBe(26);
    expect(b.finalSignoffPending).toBe(false);
    expect(b.signoffReviewers).toBe(2);
    expect(b.signoffAgreement).toBe(40);
    expect(
      b.supportedIndexDisposition +
        b.supportedActiveDisposition +
        b.unclassified,
    ).toBe(40);
    expect(
      b.suspectedIndexSupportedFinal +
        b.suspectedActiveSupportedFinal,
    ).toBe(26);
    expect(b.queueFrozenBeforeReading).toBe(true);
  });
});
