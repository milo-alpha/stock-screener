import { describe, expect, test } from "bun:test";
import { sec13fFor, SEC13F_COVERAGE, I_SHADOW_SUMMARY } from "./sec13f";
import scanData from "./scan-data.json";

describe("sec13fFor", () => {
  test("coverage 517/518, panel 8794 (Python market-wide), periods Q2->Q3 2026", () => {
    expect(SEC13F_COVERAGE.coverage).toBe(517);
    expect(SEC13F_COVERAGE.universe).toBe(518);
    expect(SEC13F_COVERAGE.panelManagers).toBe(8794);
    expect(SEC13F_COVERAGE.periodPrev).toBe("2026-06-30");
    expect(SEC13F_COVERAGE.periodCurr).toBe("2026-09-30");
  });

  test("every scan symbol resolves; ANT/MDLN/VYLR unknown (ANT/MDLN joined pool 2026-12-22, no 13F mapping yet)", () => {
    const symbols = (scanData as { results: { symbol: string }[] }).results.map(
      (r) => r.symbol,
    );
    expect(symbols).toHaveLength(518);
    const unknown = symbols.filter((s) => sec13fFor(s).status === "unknown");
    expect(unknown.sort()).toEqual(["ANT", "MDLN", "VYLR"]);
    const quarantined = symbols.filter(
      (s) => sec13fFor(s).status === "quarantined",
    );
    expect(quarantined).toEqual(["XOM"]);
  });

  test("AAPL panel counts and delta", () => {
    const a = sec13fFor("AAPL");
    expect(a.status).toBe("ok");
    expect(a.panelManagersPrev).toBe(6073);
    expect(a.panelManagersCurr).toBe(6105);
    expect(a.panelDelta).toBe(32);
    expect(a.cusipCurr).toBe("037833100");
  });

  test("new110 batch present (BAC, SPCX)", () => {
    expect(sec13fFor("BAC").status).toBe("ok");
    const spcx = sec13fFor("SPCX");
    expect(spcx.panelManagersPrev).toBe(1737);
    expect(spcx.panelManagersCurr).toBe(2738);
    expect(spcx.panelDelta).toBe(1001);
  });

  test("XOM quarantined: delta suppressed, never the corporate-action artifact", () => {
    const x = sec13fFor("XOM");
    expect(x.status).toBe("quarantined");
    expect(x.panelDelta).toBeNull();
    expect(x.note).toContain("quarantined");
  });

  test("VYLR unknown with nulls, not guessed", () => {
    const v = sec13fFor("VYLR");
    expect(v.status).toBe("unknown");
    expect(v.panelDelta).toBeNull();
    expect(v.panelManagersCurr).toBeNull();
  });

  test("I v1 ENFORCED ledger reconciles 92/423/3/0 = 518; gate unmet, operator decision (not a gate pass)", () => {
    expect(I_SHADOW_SUMMARY.version).toBe("i.public_13f_broadening.v1");
    expect(I_SHADOW_SUMMARY.mode).toBe("enforced");
    expect(I_SHADOW_SUMMARY.promotionGate).toContain("operator");
    expect(I_SHADOW_SUMMARY.pass).toBe(92);
    expect(I_SHADOW_SUMMARY.fail).toBe(423);
    expect(I_SHADOW_SUMMARY.unknown).toBe(3);
    expect(I_SHADOW_SUMMARY.not_applicable).toBe(0);
    expect(I_SHADOW_SUMMARY.total).toBe(518);
    expect(I_SHADOW_SUMMARY.reconciles).toBe(true);
    expect(I_SHADOW_SUMMARY.promoted).toBe(false);
    expect(I_SHADOW_SUMMARY.cohortResolved).toBe(8794);
    expect(I_SHADOW_SUMMARY.cohortReference).toBe(8962);
    expect(I_SHADOW_SUMMARY.cohortResolutionPct).toBe(98.13);
  });

  test("I v1 enforced per-stock outcomes (= official I): AAPL fail, ACN pass, OKE/XOM/VYLR unknown", () => {
    const aapl = sec13fFor("AAPL").iShadow;
    // H0 6073 -> H1 6105, gain 32 < required ceil(5%*6073)=304.
    expect(aapl.outcome).toBe("fail");
    expect(aapl.reason).toBe("broadening_below_threshold");
    expect(aapl.requiredGain).toBe(304);
    expect(aapl.delta).toBe(32);
    expect(aapl.diagnosticsGateI).toBe(false);
    expect(aapl.ownershipPct).toBeNull();
    expect(aapl.top1Pct).toBeNull();

    const acn = sec13fFor("ACN").iShadow;
    expect(acn.outcome).toBe("pass");
    expect(acn.reason).toBeNull();
    expect((acn.delta ?? 0) >= (acn.requiredGain ?? Infinity)).toBe(true);

    const oke = sec13fFor("OKE");
    expect(oke.status).toBe("ok"); // descriptive cross-mapped delta kept
    expect(oke.panelDelta).toBe(-69);
    expect(oke.iShadow.outcome).toBe("unknown"); // aggregate-ledger artifact gate
    expect(oke.iShadow.reason).toBe("possible_corporate_action_artifact");

    const xom = sec13fFor("XOM").iShadow;
    expect(xom.outcome).toBe("unknown");
    expect(xom.delta).toBeNull(); // artifact delta suppressed

    const vylr = sec13fFor("VYLR").iShadow;
    expect(vylr.outcome).toBe("unknown");
    expect(vylr.reason).toBe("no_cusip_figi_mapping");
    expect(vylr.h0).toBeNull();
  });

  test("enforced I counts over the current scan pool: 91/422/5 (ledger stays 92/423/3 on the institutional universe; ALNY/CRWV left, ANT/MDLN joined unknown)", () => {
    const symbols = (scanData as { results: { symbol: string }[] }).results.map(
      (r) => r.symbol,
    );
    const counts = { pass: 0, fail: 0, unknown: 0, not_applicable: 0 };
    for (const s of symbols) counts[sec13fFor(s).iShadow.outcome] += 1;
    expect(counts).toEqual({ pass: 91, fail: 422, unknown: 5, not_applicable: 0 });
    const unknownSymbols = symbols.filter(
      (s) => sec13fFor(s).iShadow.outcome === "unknown",
    );
    expect(unknownSymbols.sort()).toEqual(["ANT", "MDLN", "OKE", "VYLR", "XOM"]);
  });

  test("delta arithmetic holds for all ok rows", () => {
    const symbols = (scanData as { results: { symbol: string }[] }).results.map(
      (r) => r.symbol,
    );
    for (const s of symbols) {
      const e = sec13fFor(s);
      if (e.status === "ok") {
        expect(e.panelDelta).toBe(
          (e.panelManagersCurr ?? 0) - (e.panelManagersPrev ?? 0),
        );
      }
    }
  });
});
