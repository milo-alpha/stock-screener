import { describe, expect, test } from "bun:test";
import {
  challengerFor,
  CHALLENGER_META,
  CHALLENGER_ROWS,
} from "./i-challenger";

// I challenger shadow + audit (run iv2chal-a1bb48b0ef2fddc1):
// shadow/audit only, expandable 13F detail only. Official I stays
// the enforced I v1 outcome (ledger 92/423/3) — nothing here gates.
describe("i challenger shadow (shadow/audit only)", () => {
  test("meta: shadow-only, never gates, ledgers + audit counts", () => {
    expect(CHALLENGER_META.runId).toBe("iv2chal-a1bb48b0ef2fddc1");
    expect(CHALLENGER_META.candidateId).toBe(
      "i.broadening_latest_prior_positive.v2c",
    );
    expect(CHALLENGER_META.frozenV2CandidateId).toBe(
      "i.broadening_persistence.v2",
    );
    expect(CHALLENGER_META.shadowOnly).toBe(true);
    expect(CHALLENGER_META.gatesCanSlimI).toBe(false);
    expect(CHALLENGER_META.enforced).toBe(false);
    expect(CHALLENGER_META.promotionGateMet).toBe(false);
    expect(CHALLENGER_META.scheduledCandidates).toBe(0);
    expect(CHALLENGER_META.cutoffAt).toBe("2026-11-30");
    expect(CHALLENGER_META.pairs).toEqual([
      ["2026-03-31", "2026-06-30"],
      ["2026-06-30", "2026-09-30"],
    ]);
    // Official I v1 ledger untouched.
    expect(CHALLENGER_META.v1Ledger).toEqual({ pass: 92, fail: 423, unknown: 3 });
    expect(CHALLENGER_META.challengerLedger).toEqual({
      pass: 67,
      fail: 446,
      unknown: 5,
      total: 518,
      reconciles: true,
    });
    expect(CHALLENGER_META.frozenV2Ledger).toEqual({
      pass: 40,
      fail: 473,
      unknown: 5,
      total: 518,
      reconciles: true,
    });
    expect(CHALLENGER_META.audit).toEqual({
      onePairTotal: 170,
      priorPassLatestFail: 117,
      latestPassPriorFail: 53,
      v1PassV2FailTotal: 52,
      v1PassV2FailPriorNegative: 25,
      v1PassV2FailPriorPositive: 27,
      challengerAdmits: 27,
      challengerRejects: 25,
    });
    expect(CHALLENGER_META.sensitivityGrid.map((g) => g.capPct)).toEqual([
      0, 1, 2, 3, 5,
    ]);
    expect(CHALLENGER_META.sensitivityGrid.map((g) => g.pass)).toEqual([
      67, 60, 53, 50, 40,
    ]);
    expect(CHALLENGER_META.sensitivityMonotonicPass).toBe(true);
  });

  test("embedded rows reconcile to the meta ledgers", () => {
    const rows = Object.values(CHALLENGER_ROWS);
    expect(rows.length).toBe(518);
    const count = (pick: (r: (typeof rows)[number]) => string) => {
      const c = { pass: 0, fail: 0, unknown: 0 };
      for (const r of rows) c[pick(r) as keyof typeof c] += 1;
      return c;
    };
    expect(count((r) => r.v1)).toEqual({ pass: 92, fail: 423, unknown: 3 });
    expect(count((r) => r.v2)).toEqual({ pass: 40, fail: 473, unknown: 5 });
    expect(count((r) => r.challenger)).toEqual({
      pass: 67,
      fail: 446,
      unknown: 5,
    });
    for (const g of CHALLENGER_META.sensitivityGrid) {
      expect(count((r) => r.capped[String(g.capPct)] ?? "unknown")).toEqual({
        pass: g.pass,
        fail: g.fail,
        unknown: g.unknown,
      });
    }
  });

  test("ABNB: challenger pass (prior +11 positive below hurdle), frozen v2 fail", () => {
    const r = challengerFor("ABNB");
    expect(r.status).toBe("known");
    expect(r.v1).toBe("pass");
    expect(r.frozenV2).toBe("fail");
    expect(r.frozenV2Reason).toBe("broadening_in_one_pair_only");
    expect(r.challenger).toBe("pass");
    expect(r.challengerReason).toBeNull();
    expect(r.priorGainSign).toBe("positive");
    expect(r.pairs[0]).toMatchObject({
      from: "2026-03-31",
      to: "2026-06-30",
      holdersFrom: 1268,
      holdersTo: 1279,
      gain: 11,
      requiredGain: 64,
      broadening: false,
    });
    expect(r.pairs[1]).toMatchObject({
      from: "2026-06-30",
      to: "2026-09-30",
      holdersFrom: 1295,
      holdersTo: 1404,
      gain: 109,
      requiredGain: 65,
      broadening: true,
    });
    expect(r.capped.map((c) => c.outcome)).toEqual([
      "pass",
      "fail",
      "fail",
      "fail",
      "fail",
    ]);
  });

  test("ACN: challenger fail, prior gain negative (true reversal)", () => {
    const r = challengerFor("ACN");
    expect(r.v1).toBe("pass");
    expect(r.frozenV2).toBe("fail");
    expect(r.challenger).toBe("fail");
    expect(r.challengerReason).toBe("prior_gain_not_positive");
    expect(r.priorGainSign).toBe("negative");
    expect(r.pairs[0]).toMatchObject({
      holdersFrom: 2105,
      holdersTo: 1858,
      gain: -247,
      requiredGain: 106,
      broadening: false,
    });
    expect(r.pairs[1]).toMatchObject({
      holdersFrom: 1880,
      holdersTo: 2035,
      gain: 155,
      requiredGain: 94,
      broadening: true,
    });
    expect(r.capped.every((c) => c.outcome === "fail")).toBe(true);
  });

  test("unknown never coerced: VYLR/SYY in-run unknown, ANT/MDLN not in shadow universe", () => {
    for (const [symbol, reason] of [
      ["VYLR", "no_cusip_mapping"],
      ["SYY", "cusip_not_in_aggregate"],
      ["OKE", "multiple_cusips_not_unioned"],
      ["ANT", "not_in_shadow_universe"],
      ["MDLN", "not_in_shadow_universe"],
    ] as const) {
      const r = challengerFor(symbol);
      expect(r.status).toBe("unknown");
      expect(r.challenger).toBe("unknown");
      expect(r.frozenV2).toBe("unknown");
      expect(r.challengerReason).toBe(reason);
      expect(r.priorGainSign).toBeNull();
      expect(r.pairs.every((p) => p.holdersFrom === null && p.gain === null)).toBe(true);
      expect(r.capped.every((c) => c.outcome === "unknown")).toBe(true);
    }
  });
});
