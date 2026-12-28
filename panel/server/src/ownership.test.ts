import { describe, expect, test } from "bun:test";
import { ownershipFor, OWNERSHIP_META, OWNERSHIP_TICKERS } from "./ownership";
import scanData from "./scan-data.json";

const symbols = (scanData as { results: { symbol: string }[] }).results.map(
  (r) => r.symbol,
);

describe("ownershipFor (ownership_profile.v2 diagnostic)", () => {
  test("meta: run, periods, diagnostic-only, never gates I", () => {
    expect(OWNERSHIP_META.version).toBe("ownership_profile.v2");
    expect(OWNERSHIP_META.runId).toBe("own-12393db3d59fd599");
    expect(OWNERSHIP_META.priorPeriodOfReport).toBe("2026-06-30");
    expect(OWNERSHIP_META.periodOfReport).toBe("2026-09-30");
    expect(OWNERSHIP_META.diagnosticOnly).toBe(true);
    expect(OWNERSHIP_META.gatesCanSlimI).toBe(false);
    expect(OWNERSHIP_META.counts.computed).toBe(514);
    expect(OWNERSHIP_META.counts.unknownNoCusip).toBe(4);
    expect(OWNERSHIP_META.counts.institutionalPctKnown).toBe(246);
    expect(OWNERSHIP_META.counts.denominatorApprox8_30d).toBe(16);
    expect(OWNERSHIP_META.counts.conflict).toBe(20);
    expect(OWNERSHIP_META.counts.conflictLegacy).toBe(498);
    expect(OWNERSHIP_META.counts.trend4qKnown).toBe(514);
    expect(OWNERSHIP_META.counts.fundLensKnown).toBe(514);
    expect(OWNERSHIP_META.counts.insiderKnown).toBe(475);
    expect(OWNERSHIP_META.counts.insiderCluster).toBe(1);
    expect(OWNERSHIP_META.counts.def14aParsed).toBe(320);
    expect(OWNERSHIP_META.counts.schedule13dgKnown).toBe(496);
    expect(OWNERSHIP_META.counts.schedule13dgPctParsed).toBe(354);
    expect(OWNERSHIP_META.def14aDispositions).toEqual({
      parsed: 321,
      unknown: 179,
      noProxyFound: 18,
    });
    expect(OWNERSHIP_META.mandateCrosswalk).toEqual({
      registrants: 1248,
      exactName: 6,
      holdingsContainmentCandidate: 7,
      unmapped: 1235,
      evidenceGenerated: 0,
    });
    expect(OWNERSHIP_META.trendPeriods).toEqual([
      "2025-12-31",
      "2026-03-31",
      "2026-06-30",
      "2026-09-30",
    ]);
    expect(OWNERSHIP_META.nportEvidenceManagers).toBe(0);
  });

  test("every scan symbol resolves; only ANT/MDLN/SYY/VYLR unknown", () => {
    expect(symbols).toHaveLength(518);
    expect(Object.keys(OWNERSHIP_TICKERS)).toHaveLength(518);
    const unknown = symbols.filter(
      (s) => ownershipFor(s).status === "unknown",
    );
    expect(unknown.sort()).toEqual(["ANT", "MDLN", "SYY", "VYLR"]);
    for (const s of unknown) {
      const p = ownershipFor(s);
      expect(p.reason).toBe("no_cusip_figi_mapping");
      expect(p.concentration).toBeNull();
      expect(p.institutionalPct).toBeNull();
      expect(p.institutionalPctApprox).toBeNull();
      expect(p.trend4q).toBeNull();
      expect(p.fundLens).toBeNull();
      expect(p.insider).toBeNull();
      expect(p.def14a).toBeNull();
      expect(p.schedule13dg).toBeNull();
      expect(p.qualityFinding?.state).toBe("unavailable");
    }
  });

  test("AAPL concentration, top holder, cohort flow, denominator", () => {
    const a = ownershipFor("AAPL");
    expect(a.status).toBe("known");
    expect(a.concentration?.holderCount).toBe(6169);
    expect(a.concentration?.top1PctReported).toBeCloseTo(0.122178, 5);
    expect(a.concentration?.top10PctReported).toBeCloseTo(0.496131, 5);
    expect(a.concentration?.effectiveHolders).toBeCloseTo(26.12, 1);
    expect(a.concentration?.topHolders).toHaveLength(10);
    expect(a.concentration?.topHolders[0]?.name).toBe("BlackRock, Inc.");
    expect(a.concentration?.topHolders[0]?.broadBookBadge).toBe(true);
    expect(a.changes?.new).toBe(119);
    expect(a.changes?.exit).toBe(87);
    expect(a.changes?.conflictFlag).toBe(true);
    expect(a.changes?.conflictEvidence.directionDisagreement).toBe(true);
    expect(a.institutionalPct).toBeCloseTo(0.651681, 5);
    expect(a.denominator?.concept).toBe("CommonStockSharesOutstanding");
    expect(a.denominator?.periodEnd).toBe("2026-09-26");
    expect(a.denominator?.approximate).toBe(true);
    expect(a.flags).toContain("denominator_preceding_within_7d_approximate");
    expect(a.institutionalPctApprox).toBeNull();
    expect(a.trend4q?.holderCounts).toEqual([5893, 6011, 6196, 6169]);
    expect(a.trend4q?.directionScore).toBe(1);
    expect(a.fundLens?.seriesCount).toBe(96);
    expect(a.fundLens?.byMandateBucket.index_tracking?.series).toBe(5);
    expect(a.fundLens?.byMandateBucket.unclassified?.series).toBe(91);
    expect(a.fundLens?.topSeries[0]?.seriesName).toBe(
      "Washington Mutual Investors Fund",
    );
    expect(a.insider?.status).toBe("known");
    expect(a.insider?.clusterSignal).toBe(false);
    expect(a.insider?.salesInWindow).toBe(7);
    expect(a.def14a?.status).toBe("parsed");
    expect(a.def14a?.filedDate).toBe("2026-01-08");
    expect(a.qualityFinding?.materialConflict).toBe(false);
    expect(a.qualityFinding?.legacyConflictFlag).toBe(true);
  });

  test("mandate all unknown (no N-PORT evidence); broad book never passive", () => {
    for (const s of symbols) {
      const p = ownershipFor(s);
      if (p.status !== "known" || !p.mandate) continue;
      expect(p.mandate.buckets.known_passive?.managers).toBe(0);
      expect(p.mandate.buckets.known_active?.managers).toBe(0);
      expect(p.mandate.buckets.known_mixed?.managers).toBe(0);
      expect(p.mandate.buckets.mandate_unknown?.pctReported).toBe(1);
      expect(p.mandate.broadBookBadge.rule).toContain("never passive");
      expect(p.mandate.doubleCountGuard.reconciles).toBe(true);
      for (const h of p.concentration?.topHolders ?? []) {
        expect(h.mandateContext).toBe("mandate_unknown");
      }
    }
  });

  test("denominator unknown stays null with reason (252), nearest fact provenance only", () => {
    const unknownDenom = symbols.filter(
      (s) => ownershipFor(s).denominator?.status === "unknown",
    );
    expect(unknownDenom).toHaveLength(252);
    for (const s of unknownDenom) {
      const p = ownershipFor(s);
      expect(p.institutionalPct).toBeNull();
      expect(p.institutionalPctApprox).toBeNull();
      expect(p.denominator?.sharesOutstanding).toBeNull();
      expect(p.denominator?.reason).toBeTruthy();
      for (const h of p.concentration?.topHolders ?? []) {
        expect(h.pctOutstanding).toBeNull();
      }
    }
    const a = ownershipFor("A");
    expect(a.denominator?.reason).toBe(
      "no_shares_outstanding_within_30d_before_period",
    );
    expect(a.denominator?.nearestFact?.periodEnd).toBe("2026-08-26");
    expect(a.denominator?.nearestFact?.note).toContain("not used as denominator");
  });

  test("approx 8-30d institutional % labelled separate from strict (+16)", () => {
    const approx = symbols.filter(
      (s) => ownershipFor(s).institutionalPctApprox !== null,
    );
    expect(approx).toHaveLength(16);
    for (const s of approx) {
      const p = ownershipFor(s);
      expect(p.institutionalPct).toBeNull();
      expect(p.denominator?.denominatorTier).toBe("approx_preceding_8_30d");
      expect(p.denominator?.ageDays).toBeGreaterThanOrEqual(8);
      expect(p.denominator?.ageDays).toBeLessThanOrEqual(30);
      expect(p.flags).toContain("denominator_approx_preceding_8_30d");
    }
    expect(ownershipFor("ADBE").institutionalPctApprox).toBeCloseTo(0.822694, 5);
    const strict = symbols.filter(
      (s) => ownershipFor(s).institutionalPct !== null,
    );
    expect(strict).toHaveLength(246);
  });

  test("quality v2 material conflict 20, legacy flag retained 498", () => {
    const material = symbols.filter(
      (s) => ownershipFor(s).qualityFinding?.materialConflict,
    );
    expect(material).toHaveLength(20);
    for (const s of material) {
      expect(ownershipFor(s).qualityFinding?.reasons.length).toBeGreaterThan(0);
      expect(ownershipFor(s).qualityFinding?.state).toBe("material_conflict");
    }
    const legacy = symbols.filter(
      (s) => ownershipFor(s).qualityFinding?.legacyConflictFlag,
    );
    expect(legacy).toHaveLength(498);
    for (const s of legacy) {
      expect(ownershipFor(s).changes?.conflictFlag).toBe(true);
    }
  });

  test("trend4q + fundLens known 514; fund buckets never active-labelled", () => {
    let trend = 0;
    let fund = 0;
    for (const s of symbols) {
      const p = ownershipFor(s);
      if (p.trend4q?.status === "known") {
        trend += 1;
        expect(p.trend4q.holderCounts).toHaveLength(4);
        expect(p.trend4q.steps).toHaveLength(3);
        expect(p.trend4q.holderCounts[3]).toBe(p.concentration?.holderCount);
      }
      if (p.fundLens?.status === "known") {
        fund += 1;
        for (const key of Object.keys(p.fundLens.byMandateBucket)) {
          expect(["index_tracking", "unclassified"]).toContain(key);
        }
        const bucketSeries = Object.values(p.fundLens.byMandateBucket).reduce(
          (n, b) => n + b.series,
          0,
        );
        expect(bucketSeries).toBe(p.fundLens.seriesCount);
      }
    }
    expect(trend).toBe(514);
    expect(fund).toBe(514);
  });

  test("insider known 475, one shadow cluster (COO); unknown stays unknown", () => {
    const known = symbols.filter(
      (s) => ownershipFor(s).insider?.status === "known",
    );
    expect(known).toHaveLength(475);
    const cluster = symbols.filter(
      (s) => ownershipFor(s).insider?.clusterSignal,
    );
    expect(cluster).toEqual(["COO"]);
    const coo = ownershipFor("COO");
    expect(coo.insider?.cluster30d?.distinctOfficersDirectors).toBe(3);
    expect(coo.insider?.cluster30d?.purchases).toBe(5);
    expect(coo.insider?.shadowOnly).toBe(true);
    const unknown = symbols.filter(
      (s) => ownershipFor(s).insider?.status === "unknown",
    );
    expect(unknown).toHaveLength(39);
    for (const s of unknown) {
      expect(ownershipFor(s).insider?.reason).toBeTruthy();
      expect(ownershipFor(s).insider?.clusterSignal).toBeNull();
    }
  });

  test("def14a full universe: parsed 320 known tickers; rest unknown with reason", () => {
    const parsed = symbols.filter(
      (s) => ownershipFor(s).def14a?.status === "parsed",
    );
    expect(parsed).toHaveLength(320);
    for (const s of parsed) {
      expect(ownershipFor(s).def14a?.filedDate).toBeTruthy();
      expect(ownershipFor(s).def14a?.groupShares).not.toBeNull();
    }
    const unknown = symbols.filter(
      (s) => ownershipFor(s).def14a?.status === "unknown",
    );
    expect(unknown).toHaveLength(194);
    for (const s of unknown) {
      expect(ownershipFor(s).def14a?.reason).toBeTruthy();
      expect(ownershipFor(s).def14a?.groupShares).toBeNull();
    }
  });

  test("schedule13dg separate 5%+ lens: known 496 with filings, placeholder rows dropped", () => {
    const withFilings = symbols.filter(
      (s) => (ownershipFor(s).schedule13dg?.filings.length ?? 0) > 0,
    );
    expect(withFilings).toHaveLength(496);
    for (const s of withFilings) {
      const dg = ownershipFor(s).schedule13dg;
      expect(dg?.status).toBe("known");
      expect(dg?.filings.length).toBeLessThanOrEqual(5);
      for (const f of dg?.filings ?? []) {
        expect(f.form).toBeTruthy();
        expect(f.filedDate).toMatch(/^\d{4}-\d{2}-\d{2}$/);
        if (f.percentOfClass !== null) {
          expect(f.percentOfClass).toBeGreaterThanOrEqual(0);
          expect(f.percentOfClass).toBeLessThanOrEqual(100);
        }
      }
    }
    const noFeed = symbols.filter(
      (s) =>
        ownershipFor(s).schedule13dg?.reason ===
        "no_13dg_found_in_subject_feed",
    );
    expect(noFeed).toHaveLength(18);
    for (const s of noFeed) {
      expect(ownershipFor(s).schedule13dg?.filings).toEqual([]);
    }
    const a = ownershipFor("AAPL");
    expect(a.schedule13dg?.filings[0]?.form).toContain("SC 13D");
    expect(a.schedule13dg?.filings[0]?.filedDate).toBe("2026-12-22");
  });

  test("over-100% flagged, never clamped (20)", () => {
    const over = symbols.filter(
      (s) => (ownershipFor(s).institutionalPct ?? 0) > 1,
    );
    expect(over).toHaveLength(20);
    for (const s of over) {
      expect(ownershipFor(s).flags).toContain(
        "reported_shares_over_100pct_of_outstanding",
      );
    }
  });

  test("cohort flow arithmetic: panel holders reconcile", () => {
    for (const s of symbols) {
      const ch = ownershipFor(s).changes;
      if (!ch) continue;
      expect(ch.new + ch.adding + ch.trimming + ch.unchanged).toBe(
        ch.panelHoldersCurrent,
      );
      expect(ch.exit + ch.adding + ch.trimming + ch.unchanged).toBe(
        ch.panelHoldersPrior,
      );
    }
  });
});
