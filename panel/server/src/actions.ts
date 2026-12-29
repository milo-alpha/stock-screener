import { defineAction, z, type ActionsModule } from "@hatch/space-sdk";
import { asc, eq } from "drizzle-orm";
import * as schema from "./schema";
import scanData from "./scan-data.json";
import chartsData from "./charts.json";
import weeklyChartsData from "./weekly-charts.json";
import {
fetchFundamentals,
fetchInsider,
resolveCik,
type FundamentalsPanel,
type InsiderSummary,
} from "./edgar-tools-thin";
import { sec13fFor, MARKET_WIDE_13F, I_SHADOW_SUMMARY } from "./sec13f";
import {
  mergeMovers,
  parseCnnPayload,
  type LiveMoversPayload,
} from "./live-parse";
import { ownershipFor, OWNERSHIP_META } from "./ownership";
import { challengerFor, CHALLENGER_META } from "./i-challenger";
import { DIAGNOSTIC_SUMMARY } from "./diagnostic-summary";
import {
  PATTERN_SCAN_META,
  patternEntriesFor,
  patternScan,
  patternSummaryFor,
  stockPatterns,
} from "./pattern-scan";
import {
  normalizeCanSlimEvidence,
  summarizeCanSlim,
  type RuleOutcome,
} from "./canslim";
import { SCAN_CHANGES } from "./changes";
import releaseData from "./release-data.json";
import {
  ownershipDistributionReport,
  summarizeYahooFallbackDiagnostic,
  type YahooDiagnosticRow,
} from "./holders-distribution";

// Real scan snapshot (asOf 2026-12-21, 518-stock union of
// S&P 500 (503) + NASDAQ-100 (101) + Dow Jones (30), deduped by symbol;
// each stock carries its `indices` membership): sector, sparkline, Finviz
// links, patterns, all-518 charts, volumeRatio50, three S modes, 8-K
// catalyst proxy, sentiment (CNN Fear & Greed primary, self-computed
// replica v4 fallback, VIX, breadth), rankings, candlestick signals
// (muse.candle.v2: bias + short/macro trend + needsConfirm, no composite
// score) and chart patterns (muse.chart_patterns.v2, incl. wedge /
// broadening / pipe / high-tight flag / island reversal detectors). RS ranks
// within the expanded union pool, so ratings are not directly comparable
// to the earlier S&P 500-only snapshot. Screener data does not refresh
// live; only CNN sentiment + market indices refresh manually.
const ruleStatus = z.enum(["pass", "fail", "unknown"]);
// CAN SLIM letters/status can be not_applicable (engine aggregate
// removes NA first; zero remaining -> NA). Minervini/S modes stay
// three-state.
const canSlimStatus = z.enum(["pass", "fail", "unknown", "not_applicable"]);
const indexMembership = z.array(z.enum(["SPX", "NDX", "DJI"]));

const epsPoint = z.object({
  end: z.string(),
  val: z.number(),
  filed: z.string(),
});

// Self-computed structure summary (muse.structure.v1, descriptive and
// unvalidated — not Finviz labels): derived server-side from the same
// snapshot's per-symbol chart payload (srZones / trendlines / 120 bars in
// charts.json) so screener conditions can use Horizontal S/R, TL
// Resistance/Support, Multiple Top/Bottom and Channel direction without
// a new data source. Definitions live beside computeStructure below.
const srZoneSummary = z.object({
  low: z.number(),
  high: z.number(),
  mid: z.number(),
  distPct: z.number(),
  touches: z.number(),
});
const multipleSummary = z.object({
  touches: z.number(),
  level: z.number(),
  distPct: z.number(),
  lastTouchBarsAgo: z.number(),
});
const structureSchema = z.object({
  version: z.string(),
  sr: z.object({
    zoneCount: z.number(),
    support: srZoneSummary.nullable(),
    resistance: srZoneSummary.nullable(),
    atPrice: srZoneSummary.nullable(),
    maxTouches: z.number(),
  }),
  trendlines: z.array(
    z.object({
      kind: z.enum(["support", "resistance"]),
      direction: z.enum(["up", "down", "flat"]),
      slopePctPer20: z.number(),
      projected: z.number(),
      distPct: z.number(),
    }),
  ),
  multipleTop: multipleSummary.nullable(),
  multipleBottom: multipleSummary.nullable(),
  channel: z
    .object({
      direction: z.enum(["up", "down", "flat"]),
      slopePctPer20: z.number(),
    })
    .nullable(),
});
type StructureSummary = z.infer<typeof structureSchema>;

// Pattern Scan entry (muse.pattern_engine.v1, asOf 2026-12-21):
// descriptive geometry only. quality = 0-100 geometric fit, NOT a win
// probability. rr = descriptive level arithmetic (entry/trigger, stop,
// measured target), NOT advice; rr null + rrReason when unknown
// (missing target, direction undetermined, extended/expired,
// unreasonable levels...). status5: forming / just_breakout (first
// close beyond trigger within 3 bars) / confirmed / extended (>5%
// past trigger) / expired (invalidated or stale crossing).
const patternEntrySchema = z.object({
  pattern: z.string(),
  nameZh: z.string(),
  direction: z.enum(["bullish", "bearish", "neutral"]),
  status5: z.enum(["forming", "just_breakout", "confirmed", "extended", "expired"]),
  quality: z.number(),
  trigger: z.number().nullable(),
  stop: z.number().nullable(),
  target: z.number().nullable(),
  distPct: z.number().nullable(),
  timeframe: z.string(),
  rr: z.number().nullable(),
  rrStatus: z.string(),
  rrReason: z.string().nullable(),
  entry: z.number().nullable(),
  riskPct: z.number().nullable(),
  rewardPct: z.number().nullable(),
  trendGate: z.string().nullable().optional(),
  legacyState: z.string().nullable().optional(),
});

const stockSchema = z.object({
  symbol: z.string(),
  name: z.string(),
  sector: z.string(),
  indices: indexMembership,
  spark20: z.array(z.number()),
  hasChart: z.boolean(),
  pat: z.object({
    pattern: z.string().nullable(),
    state: z.string(),
    pivot: z.number().nullable(),
    invalidation: z.number().nullable(),
    distPct: z.number().nullable(),
    confirmVolRatio: z.number().nullable(),
    atr14: z.number().nullable(),
    trendOk: z.boolean().nullable(),
    contractions: z.array(z.number()),
    triggeredAt: z.string().nullable(),
    confirmedAt: z.string().nullable(),
    version: z.string(),
  }),
  candle: z.object({
    status: z.string(),
    signals: z.array(
      z.object({
        key: z.string(),
        nameZh: z.string(),
        direction: z.enum(["bullish", "bearish", "neutral"]),
        // muse.candle.v2 unified output: bias for front-end filtering,
        // short trend (5-day return + close vs SMA10), macro trend
        // (close vs SMA50, tag only), needsConfirm for hesitation
        // patterns. Tags stay side by side; no composite score.
        bias: z.enum(["bullish", "bearish", "neutral"]),
        shortTrend: z.string(),
        macroTrend: z.string(),
        needsConfirm: z.boolean(),
        barsAgo: z.number(),
        strength: z.number(),
        volumeConfirm: z.boolean(),
        nearKeyLevel: z.boolean(),
      }),
    ),
    trendContext: z.string().nullable(),
    shortTrend: z.string().nullable(),
    macroTrend: z.string().nullable(),
    sma50: z.number().nullable(),
    version: z.string(),
  }),
  chartPat: z.object({
    status: z.string(),
    primary: z
      .object({
        pattern: z.string(),
        nameZh: z.string(),
        direction: z.enum(["bullish", "bearish", "neutral"]),
        status: z.string(),
        // phase3d: confirmed but >5% past trigger -> extended / 已延伸
        // (statusLabel 已確認/候選/已失效/結構相似… otherwise); target is
        // null when the measured move is non-positive, on the wrong side
        // of the trigger, or >100% away (panel shows —).
        extended: z.boolean(),
        statusLabel: z.string(),
        pivot: z.number().nullable(),
        neckline: z.number().nullable(),
        invalidation: z.number().nullable(),
        distPct: z.number().nullable(),
        target: z.number().nullable(),
        label: z.string().nullable(),
      })
      .nullable(),
    secondary: z.array(
      z.object({
        pattern: z.string(),
        nameZh: z.string(),
        direction: z.enum(["bullish", "bearish", "neutral"]),
        status: z.string(),
        // phase3d: confirmed but >5% past trigger -> extended / 已延伸
        // (statusLabel 已確認/候選/已失效/結構相似… otherwise); target is
        // null when the measured move is non-positive, on the wrong side
        // of the trigger, or >100% away (panel shows —).
        extended: z.boolean(),
        statusLabel: z.string(),
        pivot: z.number().nullable(),
        neckline: z.number().nullable(),
        invalidation: z.number().nullable(),
        distPct: z.number().nullable(),
        target: z.number().nullable(),
        label: z.string().nullable(),
      }),
    ),
    version: z.string(),
  }),
  structure: structureSchema,
  volumeRatio50: z.number().nullable(),
  dayChangePct: z.number().nullable(),
  gapPct: z.number().nullable(),
  rangePct: z.number().nullable(),
  dollarVolume: z.number().nullable(),
  sModes: z.object({
    base_high: z.object({ status: ruleStatus, reason: z.string().nullable() }),
    pattern: z.object({ status: ruleStatus, reason: z.string().nullable() }),
    recent_breakout: z.object({
      status: ruleStatus,
      reason: z.string().nullable(),
      confirmedAgeTradingDays: z.number().nullable(),
      confirmVolRatio: z.number().nullable(),
    }),
  }),
  catalystProxy: z.object({
    recent8k: z.boolean(),
    latest: z
      .object({
        filingDate: z.string(),
        items: z.string(),
        accession: z.string(),
        daysAgo: z.number(),
        source: z.string(),
        label: z.string(),
      })
      .nullable(),
    windowDays: z.number(),
  }),
  finvizUrl: z.string(),
  close: z.number(),
  lastBarDate: z.string(),
  rs: z
    .object({ raw: z.number(), percentile: z.number(), rating: z.number() })
    .nullable(),
  rsExclusion: z.string().nullable(),
  minervini: z.object({
    status: ruleStatus,
    passed: z.number(),
    rules: z.record(z.string(), ruleStatus),
  }),
  canSlim: z.object({
    status: canSlimStatus,
    group: z.string(),
    // Recomputed with enforced I (engine can_slim_label semantics);
    // never the stale scan-time label.
    label: z.string(),
    rules: z.record(z.string(), canSlimStatus),
    reasons: z.record(z.string(), z.string()),
    evidence: z.object({
      C: z.object({ current: epsPoint, prior: epsPoint }).nullable(),
      A: z
        .object({
          annualEps: z.array(z.number()).nullable(),
          ends: z.array(z.string()).nullable(),
          cagr: z.number().nullable(),
        })
        .nullable(),
      // Nullable: insufficient-history rows (e.g. ANT) have no S
      // evidence at all; S stays unknown, never a fabricated fail.
      S: z
        .object({
          pivot: z.number().nullable(),
          bt: z.boolean().nullable(),
          bt1: z.boolean().nullable(),
          volumeRatio: z.number().nullable(),
        })
        .nullable(),
    }),
  }),
  // Engine release cutover (Phase 7): stable securityId + pinned
  // descriptive features from the published release (release-data.json).
  // Pinned broadening is descriptive evidence; official CAN SLIM I is
  // the enforced I v1 outcome in sec13f.iShadow (below).
  securityId: z.string(),
  pinned: z.object({
    broadening: z.object({
      outcome: z.enum(["pass", "fail", "unknown"]),
      value: z.number().nullable(),
      reason: z.string().nullable(),
      panelPrior: z.number().nullable(),
      panelCurr: z.number().nullable(),
      panelManagers: z.number().nullable(),
      managersCurr: z.number().nullable(),
      periodPrev: z.string().nullable(),
      periodCurr: z.string().nullable(),
    }),
    form4: z.object({
      outcome: z.enum(["pass", "fail", "unknown"]),
      reason: z.string().nullable(),
    }),
  }),
  // SEC 13F QoQ comparable-panel manager count (primary institutional
  // evidence) plus I v1 ENFORCED outcome (i.public_13f_broadening.v1:
  // H1>=20 and gain>=max(5,ceil(5% H0)), cohort 98.13%>=95%; ledger
  // counts = I_SHADOW_SUMMARY, current pool = I_CURRENT_POOL below).
  // This outcome IS the official
  // CAN SLIM I (rules.I overridden in SCAN_WITH_STRUCTURE; unknown
  // never coerced). Enforced 2026-12-22 by operator decision;
  // promotion gate UNMET (1/2 quarter pairs, 0/2 scheduled
  // candidates) — not a gate pass. Yahoo holders fallback only. See
  // sec13f.ts. Field name iShadow kept for payload compatibility.
  sec13f: z.object({
    status: z.enum(["ok", "unknown", "quarantined"]),
    source: z.string(),
    periodPrev: z.string(),
    periodCurr: z.string(),
    panelManagers: z.number(),
    coverage: z.number(),
    universe: z.number(),
    cusipPrev: z.string().nullable(),
    cusipCurr: z.string().nullable(),
    cusipChanged: z.boolean(),
    issuer13f: z.string().nullable(),
    titleOfClass: z.string().nullable(),
    figi: z.string().nullable(),
    managersPrev: z.number().nullable(),
    managersCurr: z.number().nullable(),
    panelManagersPrev: z.number().nullable(),
    panelManagersCurr: z.number().nullable(),
    panelDelta: z.number().nullable(),
    note: z.string().nullable(),
    iShadow: z.object({
      version: z.string(),
      mode: z.literal("enforced"),
      outcome: z.enum(["pass", "fail", "unknown", "not_applicable"]),
      reason: z.string().nullable(),
      h0: z.number().nullable(),
      h1: z.number().nullable(),
      delta: z.number().nullable(),
      requiredGain: z.number().nullable(),
      minManagers: z.number(),
      cohortResolved: z.number(),
      cohortReference: z.number(),
      cohortResolutionPct: z.number(),
      ownershipPct: z.number().nullable(),
      top1Pct: z.number().nullable(),
      diagnosticsGateI: z.literal(false),
    }),
  }),
  // Pattern Scan RR summary (daily/weekly/monthly engine, asOf
  // 2026-12-21): bestActive = active pattern with known RR ranked
  // status -> quality -> RR (489/518 stocks); bestRr = max-RR active
  // pattern separately. Both null + unknownReason for 25 stocks with
  // no active pattern carrying a known RR — unknown, never zero.
  patternScan: z.object({
    bestActive: patternEntrySchema.nullable(),
    bestRr: patternEntrySchema.nullable(),
    unknownReason: z.string().nullable(),
    // Phase 6: every daily/weekly/monthly instance (slim) for the
    // main screener's unified grouped pattern conditions. rr null +
    // rrReason is unknown, never zero.
    entries: z.array(
      z.object({
        pattern: z.string(),
        direction: z.enum(["bullish", "bearish", "neutral"]),
        status5: z.enum([
          "forming", "just_breakout", "confirmed", "extended", "expired",
        ]),
        quality: z.number(),
        timeframe: z.string(),
        rr: z.number().nullable(),
        rrReason: z.string().nullable(),
        distPct: z.number().nullable(),
        trendGate: z.string().nullable(),
        legacyState: z.string().nullable(),
      }),
    ),
  }),
});

const moverRow = z.object({
  symbol: z.string(),
  name: z.string(),
  sector: z.string(),
  indices: indexMembership,
  close: z.number(),
  rs: z.number().nullable(),
  dayChangePct: z.number().nullable(),
  gapPct: z.number().nullable(),
  rangePct: z.number().nullable(),
  dollarVolume: z.number().nullable(),
  volumeRatio50: z.number().nullable(),
  distToPivotPct: z.number().nullable(),
});

const rankRow = z.object({
  symbol: z.string(),
  name: z.string(),
  sector: z.string(),
  indices: indexMembership,
  close: z.number(),
  rs: z.number().nullable(),
  volumeRatio50: z.number().nullable(),
  distToPivotPct: z.number().optional(),
});

const scanResponse = z.object({
  meta: z.object({
    asOf: z.string(),
    executedAt: z.string(),
    evidenceCutoffAt: z.string(),
    seriesSnapshotId: z.string(),
    ruleVersions: z.record(z.string(), z.string()),
    universe: z.string(),
    universeDetail: z.object({
      indexCounts: z.record(z.string(), z.number()),
      unionCount: z.number(),
      overlap: z.record(z.string(), z.number()),
      newVsSpx: z.array(z.string()),
      rsMethodologyNote: z.string(),
    }),
    constituents: z.object({
      source: z.string(),
      snapshotDate: z.string(),
      retrievedAt: z.string(),
    }),
    counts: z.record(z.string(), z.number()),
    rs: z.object({
      status: z.string(),
      coverage_T: z.number(),
      coverage_U: z.number(),
    }),
    marketProxy: z.object({
      benchmark: z.string(),
      closeAboveSma50AboveSma200: z.boolean(),
      label: z.string(),
    }),
    unknownCounts: z.record(z.string(), z.number()),
    enrichment: z.record(z.string(), z.number()),
    chartCoverage: z.number(),
    sentiment: z.object({
      primary: z.object({
        source: z.string(),
        label: z.string(),
        score: z.number(),
        rating: z.string(),
        timestamp: z.string(),
        reason: z.string(),
        cnnUnavailable: z.boolean(),
      }),
      cnn: z.object({
        score: z.number(),
        rating: z.string(),
        timestamp: z.string(),
        // Nullable: unknown stays unknown, never backfilled with the
        // current score (see live-parse.ts).
        previousClose: z.number().nullable(),
        previous1Week: z.number().nullable(),
        previous1Month: z.number().nullable(),
        previous1Year: z.number().nullable(),
        source: z.string(),
        history90: z.array(z.object({ date: z.string(), score: z.number() })),
      }),
      replica: z.object({
        score: z.number(),
        rating: z.string(),
        label: z.string(),
        version: z.string(),
        asOf: z.string(),
        role: z.string(),
        components: z.record(
          z.string(),
          z.object({
            label: z.string(),
            definition: z.string(),
            // Nullable: a component can be unavailable in a scan
            // (phase3a safeHaven had no valid score; replica is then
            // the mean of the remaining components, labelled in the
            // UI. Phase3b has all 7 components valid.)
            raw: z.number().nullable(),
            score: z.number().nullable(),
            cnnScore: z.number().nullable(),
            gapVsCnn: z.number().nullable(),
          }),
        ),
        validation90d: z.object({
          n: z.number(),
          corr: z.number(),
          mae: z.number(),
          bias: z.number(),
          note: z.string(),
        }),
        formula: z.string(),
        caveat: z.string(),
      }),
      legacy: z.object({
        v3Score: z.number(),
        v2Score: z.number(),
        oldScore: z.number(),
        oldRating: z.string(),
      }),
      vix: z.object({ close: z.number(), date: z.string(), source: z.string() }),
      breadth: z.object({
        poolSize: z.number(),
        pctAboveSma50: z.number(),
        aboveSma50: z.number(),
        sma50Denominator: z.number(),
        pctAboveSma200: z.number(),
        aboveSma200: z.number(),
        sma200Denominator: z.number(),
        advancers: z.number(),
        decliners: z.number(),
        unchanged: z.number(),
        advanceDeclineRatio: z.number(),
        new52wHighs: z.number(),
        new52wLows: z.number(),
        highLowDenominator: z.number(),
        netNewHighs: z.number(),
      }),
    }),
    rankings: z.object({
      top10ByRs: z.array(rankRow),
      top10MinerviniNearestPivot: z.array(rankRow),
      top10VolumeRatio: z.array(rankRow),
      sectorStrength: z.array(
        z.object({
          sector: z.string(),
          count: z.number(),
          medianRs: z.number(),
          minerviniPass: z.number(),
        }),
      ),
    }),
    sModeCounts: z.record(
      z.string(),
      z.object({ pass: z.number(), fail: z.number(), unknown: z.number() }),
    ),
    catalystProxyCount: z.number(),
    volumeRatio50Coverage: z.number(),
    patternEvents: z.object({
      // Unique setups after merging duplicate records created when the
      // event key carried the scan date (candidate has no trigger date);
      // firstSeenEarliest is the earliest preserved first-seen date.
      totalEvents: z.number(),
      addedThisScan: z.number(),
      updatedThisScan: z.number(),
      byState: z.record(z.string(), z.number()),
      paperMatured20d: z.number(),
      duplicatesMerged: z.number(),
      firstSeenEarliest: z.string(),
    }),
    movers: z.object({
      topGainers: z.array(moverRow),
      topLosers: z.array(moverRow),
      volumeSurge: z.array(moverRow),
      gapUp: z.array(moverRow),
      gapDown: z.array(moverRow),
      nearPivotMovers: z.array(moverRow),
      coverage: z.record(z.string(), z.number()),
    }),
    candleSignalNames: z.number(),
    candleCounts: z.record(z.string(), z.number()),
    chartPatternCounts: z.record(z.string(), z.number()),
    chartPrimaryCandidate: z.number(),
    chartPrimaryConfirmed: z.number(),
    indices: z.array(
      z.object({
        key: z.string(),
        name: z.string(),
        symbol: z.string(),
        close: z.number(),
        dayChange: z.number(),
        dayChangePct: z.number(),
        spark20: z.array(z.number()),
        date: z.string(),
        source: z.string(),
        status: z.string(),
      }),
    ),
    sectorHeatmap: z.array(
      z.object({
        sector: z.string(),
        count: z.number(),
        changeCount: z.number(),
        medianDayChangePct: z.number(),
        medianRs: z.number(),
        advancers: z.number(),
        decliners: z.number(),
      }),
    ),
    release: z.object({
      releaseId: z.string(),
      schemaVersion: z.string(),
      createdAt: z.string(),
      asOf: z.string(),
      evidenceCutoffAt: z.string(),
      featureSetId: z.string(),
      coverageActual: z.number(),
      coverageExpected: z.number(),
      broadeningPass: z.number(),
      broadeningFail: z.number(),
      broadeningUnknown: z.number(),
      form4Unknown: z.number(),
    }),
    institutional: z.object({
      holdingRows: z.number(),
      aggregateCusips: z.number(),
      aggregateCurrentCusips: z.number(),
      aggregatePriorOnlyCusips: z.number(),
      filings: z.number(),
      managersReported: z.number(),
      priorManagersReported: z.number(),
      comparablePanelManagers: z.number(),
      noticeManagers: z.number(),
      comparisons: z.object({
        broadening: z.number(), narrowing: z.number(), new: z.number(),
        exited: z.number(), unchanged: z.number(),
      }),
      denominators: z.object({
        inventoryExpected: z.number(), inventoryActual: z.number(),
        reconciliationStatus: z.string(), effectiveManagers: z.number(),
        noticeManagers: z.number(), mappingWithCusip: z.number(),
        mappingSecurities: z.number(), aggregateCusips: z.number(),
      }),
      backfillMissingPeriods: z.array(z.string()),
      yahooScheduler: z.object({
        symbols: z.number(), enqueued: z.number(), cycleDays: z.number(),
        workerRun: z.boolean(),
      }),
      drills: z.object({ status: z.string(), checks: z.number() }),
      iShadow: z.object({
        version: z.string(),
        mode: z.literal("enforced"),
        periodPrev: z.string(),
        periodCurr: z.string(),
        pass: z.number(),
        fail: z.number(),
        unknown: z.number(),
        not_applicable: z.number(),
        total: z.number(),
        expected: z.number(),
        reconciles: z.boolean(),
        minManagers: z.number(),
        cohortResolved: z.number(),
        cohortReference: z.number(),
        cohortResolutionPct: z.number(),
        promotionGate: z.string(),
        promoted: z.boolean(),
      }),
    }),
    // Phase 5: what changed since the previous scan (embedded
    // changes-data.json; descriptive transitions, see changes.ts).
    changes: z.object({
      version: z.string(),
      prevAsOf: z.string(),
      currAsOf: z.string(),
      note: z.string(),
      summary: z.object({
        universePrev: z.number(),
        universeCurr: z.number(),
        minervini8Prev: z.number(),
        minervini8Curr: z.number(),
        patActivePrev: z.number(),
        patActiveCurr: z.number(),
        chartPrimaryCandidatePrev: z.number(),
        chartPrimaryCandidateCurr: z.number(),
        chartPrimaryConfirmedPrev: z.number(),
        chartPrimaryConfirmedCurr: z.number(),
        candleNamesPrev: z.number().nullable(),
        candleNamesCurr: z.number().nullable(),
      }),
      universeAdded: z.array(z.string()),
      universeRemoved: z.array(z.string()),
      minervini8Entered: z.array(z.string()),
      minervini8Left: z.array(z.string()),
      patActiveEntered: z.array(z.string()),
      patActiveLeft: z.array(z.string()),
      patTransitions: z.array(
        z.object({
          symbol: z.string(),
          from: z.array(z.string().nullable()),
          to: z.array(z.string().nullable()),
        }),
      ),
      chartTransitions: z.array(
        z.object({
          symbol: z.string(),
          from: z.array(z.string()).nullable(),
          to: z.array(z.string()).nullable(),
        }),
      ),
      canSlimTransitions: z.record(
        z.string(),
        z.array(
          z.object({ symbol: z.string(), from: z.string(), to: z.string() }),
        ),
      ),
      rsMovers: z.array(
        z.object({
          symbol: z.string(),
          from: z.number(),
          to: z.number(),
          delta: z.number(),
        }),
      ),
    }),
    quickScreener: z.object({
      minervini8of8: z.number(),
      canSlimEvaluableCompletePass: z.number(),
      canSlimEvaluable: z.number(),
      canSlimLabel: z.string(),
      vcpCandidates: z.number(),
      cupHandleCandidates: z.number(),
      custom: z.number().nullable(),
      customLabel: z.string(),
    }),
  }),
  results: z.array(stockSchema),
});

// entries carries addedAt (watchlist.created_at) so the UI can show
// honest added-since changes. Removals are not recorded: an events
// table needs a builder migration (documented in the watch tab).
const watchlistResponse = z.object({
  symbols: z.array(z.string()),
  entries: z.array(
    z.object({ symbol: z.string(), addedAt: z.string() }),
  ),
});

const compareStatus = z.enum(["unchecked", "match", "mismatch"]);
const compareResponse = z.object({
  statuses: z.record(z.string(), compareStatus),
});

const chartResponse = z.object({
  chart: z
    .object({
      symbol: z.string(),
      bars: z.array(
        z.tuple([z.string(), z.number(), z.number(), z.number(), z.number(), z.number()]),
      ),
      atr14: z.number().nullable(),
      pivot: z.number().nullable(),
      invalidation: z.number().nullable(),
      srZones: z.array(
        z.object({
          low: z.number(),
          high: z.number(),
          role: z.string(),
          touches: z.number(),
        }),
      ),
      trendlines: z.array(
        z.object({
          kind: z.string(),
          fromIdx: z.number(),
          fromPrice: z.number(),
          toIdx: z.number(),
          toPrice: z.number(),
        }),
      ),
      pattern: z.string().nullable(),
      state: z.string(),
    })
    .nullable(),
});

// Weekly preview charts: ISO-week OHLCV aggregated from the same
// engine 2-year daily bars behind the 2026-12-21 snapshot (weekly
// close = last trading day of the week, volume summed). Served lazily
// per result page so getScan stays lean; the final bar is the current
// week to date (snapshot Monday 2026-12-21), labelled as such in UI.
const weeklyBar = z.tuple([
  z.string(), z.number(), z.number(), z.number(), z.number(), z.number(),
]);
const weeklyChartsResponse = z.object({
  charts: z.record(z.string(), z.array(weeklyBar)),
});

// ---- Structure summary computation (muse.structure.v1) ----
// Descriptive, unvalidated, self-computed from the embedded snapshot
// chart payloads only. Horizontal S/R: nearest support_candidate /
// resistance_candidate / at_price zone from srZones (roles are already
// clean: support zones sit below close, resistance above, at_price
// contains close). TL: high_pivot_line = resistance trendline,
// low_pivot_line = support; slope is linear % per 20 bars, direction
// flat within ±0.5%/20 bars, projected linearly to the last bar.
// Multiple Top/Bottom (pilot): confirmed swings (±3 bars, deduped),
// a cluster of >=3 swing highs (lows) within a 1% band, touches >=8
// bars apart, last touch within 40 bars, level -3%..+8% from close
// for a top (mirrored for a bottom), and an intervening trough (peak)
// at least 3% away from the level. Channel direction: only when a
// CHANNEL chart pattern (primary or secondary) exists; direction from
// the 60-bar close regression slope, flat within ±1%/20 bars.
interface ChartPayload {
  bars: [string, number, number, number, number, number][];
  srZones: { low: number; high: number; role: string; touches: number }[];
  trendlines: {
    kind: string;
    fromIdx: number;
    fromPrice: number;
    toIdx: number;
    toPrice: number;
  }[];
}
const round2s = (n: number) => Math.round(n * 100) / 100;

function zoneSummary(
  z: ChartPayload["srZones"][number] | undefined,
  close: number,
): z.infer<typeof srZoneSummary> | null {
  if (!z || close <= 0) return null;
  const mid = (z.low + z.high) / 2;
  return {
    low: z.low,
    high: z.high,
    mid: round2s(mid),
    distPct: round2s((mid / close - 1) * 100),
    touches: z.touches,
  };
}

function confirmedSwings(
  bars: ChartPayload["bars"],
  side: "high" | "low",
): { idx: number; price: number }[] {
  const k = 3;
  const raw: { idx: number; price: number }[] = [];
  for (let i = k; i < bars.length - k; i += 1) {
    const bar = bars[i];
    if (!bar) continue;
    const price = side === "high" ? bar[2] : bar[3];
    let extreme = true;
    for (let j = i - k; j <= i + k; j += 1) {
      const other = bars[j];
      if (!other) continue;
      const v = side === "high" ? other[2] : other[3];
      if (side === "high" ? v > price : v < price) {
        extreme = false;
        break;
      }
    }
    if (extreme) raw.push({ idx: i, price });
  }
  const out: { idx: number; price: number }[] = [];
  for (const p of raw) {
    const last = out[out.length - 1];
    if (last && p.idx - last.idx <= k) {
      if (side === "high" ? p.price > last.price : p.price < last.price) {
        out[out.length - 1] = p;
      }
    } else {
      out.push(p);
    }
  }
  return out;
}

function multipleCluster(
  bars: ChartPayload["bars"],
  close: number,
  side: "top" | "bottom",
): z.infer<typeof multipleSummary> | null {
  if (close <= 0 || bars.length < 30) return null;
  const points = confirmedSwings(bars, side === "top" ? "high" : "low");
  const lastIdx = bars.length - 1;
  let best: z.infer<typeof multipleSummary> | null = null;
  for (const seed of points) {
    const grp: { idx: number; price: number }[] = [];
    for (const p of points) {
      if (
        Math.abs(p.price / seed.price - 1) <= 0.01 &&
        grp.every((g) => Math.abs(p.idx - g.idx) >= 8)
      ) {
        grp.push(p);
      }
    }
    if (grp.length < 3) continue;
    const first = grp[0];
    const last = grp[grp.length - 1];
    if (!first || !last || lastIdx - last.idx > 40) continue;
    const level = grp.reduce((a, g) => a + g.price, 0) / grp.length;
    const dist = level / close - 1;
    if (side === "top" ? dist < -0.03 || dist > 0.08 : dist > 0.03 || dist < -0.08) {
      continue;
    }
    let excursionOk = false;
    for (let i = first.idx; i <= last.idx; i += 1) {
      const bar = bars[i];
      if (!bar) continue;
      if (side === "top" ? bar[3] <= level * 0.97 : bar[2] >= level * 1.03) {
        excursionOk = true;
        break;
      }
    }
    if (!excursionOk) continue;
    const candidate = {
      touches: grp.length,
      level: round2s(level),
      distPct: round2s(dist * 100),
      lastTouchBarsAgo: lastIdx - last.idx,
    };
    if (
      !best ||
      candidate.touches > best.touches ||
      (candidate.touches === best.touches &&
        candidate.lastTouchBarsAgo < best.lastTouchBarsAgo)
    ) {
      best = candidate;
    }
  }
  return best;
}

function computeStructure(
  chart: ChartPayload | undefined,
  close: number,
  hasChannel: boolean,
): StructureSummary {
  const empty: StructureSummary = {
    version: "muse.structure.v1",
    sr: { zoneCount: 0, support: null, resistance: null, atPrice: null, maxTouches: 0 },
    trendlines: [],
    multipleTop: null,
    multipleBottom: null,
    channel: null,
  };
  if (!chart || close <= 0) return empty;
  const zones = chart.srZones ?? [];
  const mid = (z: ChartPayload["srZones"][number]) => (z.low + z.high) / 2;
  const supports = zones.filter((z) => z.role === "support_candidate");
  const resistances = zones.filter((z) => z.role === "resistance_candidate");
  const support = supports.sort((a, b) => mid(b) - mid(a))[0];
  const resistance = resistances.sort((a, b) => mid(a) - mid(b))[0];
  const atPrice = zones.find((z) => z.role === "at_price");
  const lastIdx = chart.bars.length - 1;
  const trendlines = (chart.trendlines ?? [])
    .filter((t) => t.toIdx > t.fromIdx && t.fromPrice > 0)
    .map((t) => {
      const span = t.toIdx - t.fromIdx;
      const slopePerBar = (t.toPrice - t.fromPrice) / span;
      const slopePctPer20 = ((slopePerBar * 20) / t.fromPrice) * 100;
      const projected = t.toPrice + slopePerBar * (lastIdx - t.toIdx);
      return {
        kind: (t.kind === "high_pivot_line" ? "resistance" : "support") as
          | "support"
          | "resistance",
        direction: (slopePctPer20 > 0.5
          ? "up"
          : slopePctPer20 < -0.5
            ? "down"
            : "flat") as "up" | "down" | "flat",
        slopePctPer20: round2s(slopePctPer20),
        projected: round2s(projected),
        distPct: round2s((projected / close - 1) * 100),
      };
    });
  let channel: StructureSummary["channel"] = null;
  if (hasChannel && chart.bars.length >= 30) {
    const closes = chart.bars.slice(-60).map((b) => b[4]);
    const n = closes.length;
    const meanX = (n - 1) / 2;
    const meanY = closes.reduce((a, c) => a + c, 0) / n;
    let num = 0;
    let den = 0;
    closes.forEach((c, i) => {
      num += (i - meanX) * (c - meanY);
      den += (i - meanX) ** 2;
    });
    const slopePctPer20 = den > 0 && meanY > 0 ? ((num / den) * 20 * 100) / meanY : 0;
    channel = {
      direction: slopePctPer20 > 1 ? "up" : slopePctPer20 < -1 ? "down" : "flat",
      slopePctPer20: round2s(slopePctPer20),
    };
  }
  return {
    version: "muse.structure.v1",
    sr: {
      zoneCount: zones.length,
      support: zoneSummary(support, close),
      resistance: zoneSummary(resistance, close),
      atPrice: zoneSummary(atPrice, close),
      maxTouches: zones.reduce((a, z) => Math.max(a, z.touches), 0),
    },
    trendlines,
    multipleTop: multipleCluster(chart.bars, close, "top"),
    multipleBottom: multipleCluster(chart.bars, close, "bottom"),
    channel,
  };
}

const SCAN_WITH_STRUCTURE = (() => {
  const charts = chartsData as unknown as Record<string, ChartPayload>;
  const data = scanData as unknown as {
    meta: unknown;
    results: Record<string, unknown>[];
  };
  const releaseStocks = releaseData.stocks as unknown as Record<
    string,
    { securityId: string; broadening: unknown; form4: unknown }
  >;
  // I ENFORCED wiring (2026-12-22, operator decision; promotion gate
  // unmet — see sec13f.ts): the embedded snapshot still carries
  // rules.I="unknown" (reason i_v1_not_promoted_shadow) from the
  // shadow era. Override it here with the I v1 outcome so every
  // consumer (strip, group/status, screener can_I, CSV, pass counts)
  // sees the official enforced I. not_applicable stays
  // not_applicable (never coerced to unknown): status/group/label
  // recompute with engine aggregate semantics (canslim.ts) — NA is
  // removed first, zero remaining -> NA, unknown never removed.
  // Evidence is rename-normalized (pivotHT/BT/BT1 -> pivot/bt/bt1,
  // dropped null keys -> explicit nulls).
  const results = data.results.map((row) => {
    const symbol = String(row["symbol"] ?? "");
    const close = typeof row["close"] === "number" ? row["close"] : 0;
    const chartPat = row["chartPat"] as
      | {
          primary: { pattern: string } | null;
          secondary: { pattern: string }[];
        }
      | undefined;
    const hasChannel =
      chartPat?.primary?.pattern === "CHANNEL" ||
      (chartPat?.secondary ?? []).some((p) => p.pattern === "CHANNEL");
    const sec13f = sec13fFor(symbol);
    const iOutcome: RuleOutcome = sec13f.iShadow.outcome;
    const rawCanSlim = (row["canSlim"] ?? {}) as {
      rules?: Record<string, string>;
      reasons?: Record<string, string>;
      evidence?: unknown;
      [k: string]: unknown;
    };
    const rules: Record<string, RuleOutcome> = {};
    for (const k of ["C", "A", "N", "S", "L", "I", "M"]) {
      const v = rawCanSlim.rules?.[k];
      rules[k] =
        v === "pass" || v === "fail" || v === "not_applicable"
          ? v
          : "unknown";
    }
    rules["I"] = iOutcome;
    const reasons: Record<string, string> = { ...(rawCanSlim.reasons ?? {}) };
    if (iOutcome === "pass") delete reasons["I"];
    else reasons["I"] = sec13f.iShadow.reason ?? "broadening_below_threshold";
    const { status, group, label } = summarizeCanSlim(rules);
    return {
      ...row,
      // Embedded pat.contractions is null for non-VCP rows; schema
      // (and every consumer) expects an array. Normalize, never crash.
      pat: {
        ...((row["pat"] ?? {}) as Record<string, unknown>),
        contractions: Array.isArray(
          (row["pat"] as Record<string, unknown> | undefined)?.["contractions"],
        )
          ? (row["pat"] as Record<string, unknown>)["contractions"]
          : [],
      },
      canSlim: {
        status,
        group,
        label,
        rules,
        reasons,
        evidence: normalizeCanSlimEvidence(rawCanSlim.evidence),
      },
      structure: computeStructure(charts[symbol], close, hasChannel),
      patternScan: {
        ...patternSummaryFor(symbol),
        entries: patternEntriesFor(symbol),
      },
      sec13f,
      securityId: releaseStocks[symbol]?.securityId ?? "unknown",
      pinned: {
        broadening: releaseStocks[symbol]?.broadening ?? {
          outcome: "unknown", value: null, reason: "not_in_release",
          panelPrior: null, panelCurr: null, panelManagers: null,
          managersCurr: null, periodPrev: null, periodCurr: null,
        },
        form4: releaseStocks[symbol]?.form4 ?? {
          outcome: "unknown", reason: "not_in_release",
        },
      },
    };
  });
  const rawMeta = data.meta as Record<string, unknown>;
  const iUnknown = results.filter(
    (r) => r.canSlim.rules["I"] === "unknown",
  ).length;
  const completePass = results.filter(
    (r) => r.canSlim.status === "pass",
  ).length;
  const fullyEvaluable = results.filter((r) =>
    ["C", "A", "N", "S", "L", "I", "M"].every(
      (k) => r.canSlim.rules[k] !== "unknown",
    ),
  ).length;
  return {
    meta: {
      ...rawMeta,
      unknownCounts: {
        ...((rawMeta["unknownCounts"] as Record<string, number>) ?? {}),
        I: iUnknown,
      },
      quickScreener: {
        ...((rawMeta["quickScreener"] as Record<string, unknown>) ?? {}),
        canSlimEvaluableCompletePass: completePass,
        canSlimEvaluable: fullyEvaluable,
        canSlimLabel:
          "七項全通過先算完整通過；I 已 enforced（operator 決定，promotion gate 未過）",
      },
      release: {
        releaseId: releaseData.releaseId,
        schemaVersion: releaseData.schemaVersion,
        createdAt: releaseData.createdAt,
        asOf: releaseData.asOf,
        evidenceCutoffAt: releaseData.evidenceCutoffAt,
        featureSetId: releaseData.featureSetId,
        coverageActual: releaseData.coverage.actual,
        coverageExpected: releaseData.coverage.expected,
        broadeningPass: releaseData.summary.sec13f_qoq_broadening.pass,
        broadeningFail: releaseData.summary.sec13f_qoq_broadening.fail,
        broadeningUnknown:
          releaseData.summary.sec13f_qoq_broadening.unknown,
        form4Unknown: releaseData.summary.form4_insider_buying_90d.unknown,
      },
      institutional: { ...MARKET_WIDE_13F, iShadow: I_SHADOW_SUMMARY },
      changes: SCAN_CHANGES,
    } as Record<string, unknown>,
    results,
  };
})();

// Current-pool I v1 counts, derived from the same per-stock outcomes
// the scan payload carries (ledger counts are I_SHADOW_SUMMARY in
// sec13f.ts). Single source for every description/label that quotes
// them — do not repeat the literals.
const I_CURRENT_POOL = (() => {
  const counts = { pass: 0, fail: 0, unknown: 0, not_applicable: 0 };
  for (const r of SCAN_WITH_STRUCTURE.results) {
    counts[r.sec13f.iShadow.outcome] += 1;
  }
  return counts;
})();

// ---- Manual live refresh: CNN Fear & Greed + indices only ----
// Screener/movers/RS/sector data stay the embedded snapshot. The user taps
// the header button; nothing refreshes on a schedule. Results persist in
// live_snapshot (single row) so a reload keeps the last refreshed values.
const liveCnn = z.object({
  score: z.number(),
  rating: z.string(),
  timestamp: z.string(),
  previousClose: z.number().nullable(),
  previous1Week: z.number().nullable(),
  previous1Month: z.number().nullable(),
  previous1Year: z.number().nullable(),
  history90: z.array(z.object({ date: z.string(), score: z.number() })),
  fetchedAt: z.string(),
});
const liveIndex = z.object({
  key: z.string(),
  name: z.string(),
  symbol: z.string(),
  close: z.number(),
  dayChange: z.number(),
  dayChangePct: z.number(),
  spark20: z.array(z.number()),
  date: z.string(),
  source: z.string(),
  status: z.string(),
  // Per-index success time so a partial refresh never lends a fresh
  // timestamp to a stale quote. Optional for rows stored before this field.
  fetchedAt: z.string().optional(),
});
// Whole-market mover lists from Yahoo's predefined screener (day_gainers /
// day_losers / most_actives): these replace the snapshot rows in the
// existing 升幅 / 跌幅 / 量比異動 categories in place after a manual refresh.
// Symbols may sit outside the 518-stock scan pool.
const liveMoverRow = z.object({
  symbol: z.string(),
  name: z.string(),
  close: z.number(),
  dayChangePct: z.number().nullable(),
  volume: z.number().nullable(),
});
const liveMovers = z.object({
  gainers: z.array(liveMoverRow),
  losers: z.array(liveMoverRow),
  volume: z.array(liveMoverRow),
  fetchedAt: z.string(),
  // Per-list success time so a partial refresh never lends a fresh
  // timestamp to a retained list; null = never fetched. Optional for
  // rows stored before this field existed.
  fetchedAtByList: z
    .object({
      gainers: z.string().nullable(),
      losers: z.string().nullable(),
      volume: z.string().nullable(),
    })
    .optional(),
  source: z.string(),
});
// Market volatility indices (v2.1): Cboe official daily history for
// VIX9D / VIX / VIX3M, descriptive only — never fed into stock ranking.
// The curve uses the latest COMMON observation date across all three
// series (no forward-fill, no mixing dates); individual series may be
// newer and are labelled with their own dates. Before the first manual
// refresh an embedded real snapshot (fetched 2026-12-18) is served with
// mode "snapshot"; refresh replaces it with mode "live".
const liveVolatility = z.object({
  mode: z.enum(["snapshot", "live"]),
  source: z.string(),
  fetchedAt: z.string(),
  series: z.array(
    z.object({
      code: z.string(),
      label: z.string(),
      tenor: z.string(),
      latestDate: z.string(),
      latestClose: z.number(),
      history30: z.array(z.object({ date: z.string(), close: z.number() })),
    }),
  ),
  commonDate: z.string().nullable(),
  points: z
    .object({ VIX9D: z.number(), VIX: z.number(), VIX3M: z.number() })
    .nullable(),
  frontSlope: z.number().nullable(),
  backSlope: z.number().nullable(),
});
type LiveVolatility = z.infer<typeof liveVolatility>;

const liveResponse = z.object({
  live: z
    .object({
      cnn: liveCnn.nullable(),
      indices: z.array(liveIndex).nullable(),
      movers: liveMovers.nullable(),
      refreshedAt: z.string(),
    })
    .nullable(),
  volatility: liveVolatility,
  errors: z.array(z.string()),
});
type LiveCnn = z.infer<typeof liveCnn>;
type LiveIndex = z.infer<typeof liveIndex>;
type LiveMoverRow = z.infer<typeof liveMoverRow>;
type LiveMovers = z.infer<typeof liveMovers>;
type LiveResponse = z.infer<typeof liveResponse>;

// Same header set the engine uses (screener/sentiment_fetch.py): CNN's
// dataviz endpoint bot-blocks plain requests without browser UA + Referer.
const CNN_URL =
  "https://production.dataviz.cnn.io/index/fearandgreed/graphdata";
const BROWSER_HEADERS = {
  "User-Agent":
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MuseStockScreener/0.1",
  Accept: "application/json",
  Referer: "https://edition.cnn.com/markets/fear-and-greed",
};

const round2 = (n: number) => Math.round(n * 100) / 100;

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

async function fetchCnn(): Promise<LiveCnn> {
  const res = await fetch(CNN_URL, {
    headers: BROWSER_HEADERS,
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new Error(`CNN HTTP ${res.status}`);
  // parseCnnPayload keeps missing previous_* fields null (unknown);
  // they are never backfilled with the current score.
  return parseCnnPayload(await res.json(), new Date().toISOString());
}

const INDEX_DEFS = [
  { key: "SPX", name: "S&P 500", symbol: "^GSPC" },
  { key: "NASDAQ", name: "NASDAQ", symbol: "^IXIC" },
  { key: "DJI", name: "Dow Jones", symbol: "^DJI" },
  { key: "VIX", name: "VIX", symbol: "^VIX" },
  { key: "DXY", name: "US Dollar Index", symbol: "DX-Y.NYB" },
] as const;

function nyDate(epochSec: number): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(epochSec * 1000));
}

async function fetchIndex(def: (typeof INDEX_DEFS)[number]): Promise<LiveIndex> {
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(def.symbol)}?range=1mo&interval=1d`;
  const res = await fetch(url, {
    headers: { "User-Agent": BROWSER_HEADERS["User-Agent"] },
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new Error(`${def.key} HTTP ${res.status}`);
  const body = (await res.json()) as {
    chart?: {
      result?: {
        meta?: Record<string, unknown>;
        timestamp?: number[];
        indicators?: { quote?: { close?: (number | null)[] }[] };
      }[];
    };
  };
  const result = body.chart?.result?.[0];
  const price = num(result?.meta?.["regularMarketPrice"]);
  const marketTime = num(result?.meta?.["regularMarketTime"]);
  const stamps = result?.timestamp ?? [];
  const closesRaw = result?.indicators?.quote?.[0]?.close ?? [];
  const bars: { ts: number; close: number }[] = [];
  stamps.forEach((ts, i) => {
    const c = num(closesRaw[i]);
    if (c !== null) bars.push({ ts, close: c });
  });
  if (price === null || marketTime === null || bars.length < 2) {
    throw new Error(`${def.key} 回應不完整`);
  }
  const date = nyDate(marketTime);
  const lastBar = bars[bars.length - 1];
  const sameDay = lastBar !== undefined && nyDate(lastBar.ts) === date;
  // Intraday/after-close the last daily bar is today, so the previous close
  // is the bar before it; pre-open the last bar IS the previous close.
  const prevBar = sameDay ? bars[bars.length - 2] : lastBar;
  const prevClose = prevBar?.close ?? price;
  const spark20 = bars.slice(-20).map((b) => round2(b.close));
  if (sameDay && spark20.length > 0) spark20[spark20.length - 1] = round2(price);
  const dayChange = price - prevClose;
  return {
    key: def.key,
    name: def.name,
    symbol: def.symbol,
    close: round2(price),
    dayChange: round2(dayChange),
    dayChangePct: prevClose !== 0 ? round2((dayChange / prevClose) * 100) : 0,
    spark20,
    date,
    source: "Yahoo Finance chart API",
    status: "ok",
    fetchedAt: new Date().toISOString(),
  };
}

const MOVER_DEFS = [
  { key: "gainers", scrId: "day_gainers", label: "升幅榜" },
  { key: "losers", scrId: "day_losers", label: "跌幅榜" },
  { key: "volume", scrId: "most_actives", label: "成交量榜" },
] as const;

async function fetchMovers(
  def: (typeof MOVER_DEFS)[number],
): Promise<LiveMoverRow[]> {
  const url = `https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?count=10&scrIds=${def.scrId}`;
  const res = await fetch(url, {
    headers: { "User-Agent": BROWSER_HEADERS["User-Agent"] },
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new Error(`${def.label} HTTP ${res.status}`);
  const body = (await res.json()) as {
    finance?: {
      result?: { quotes?: Record<string, unknown>[] }[];
    };
  };
  const quotes = body.finance?.result?.[0]?.quotes ?? [];
  const rows: LiveMoverRow[] = [];
  for (const q of quotes) {
    const symbol = typeof q["symbol"] === "string" ? q["symbol"] : "";
    const close = num(q["regularMarketPrice"]);
    if (!symbol || close === null) continue;
    const pct = num(q["regularMarketChangePercent"]);
    rows.push({
      symbol,
      name:
        typeof q["shortName"] === "string" && q["shortName"]
          ? q["shortName"]
          : symbol,
      close: round2(close),
      dayChangePct: pct === null ? null : round2(pct),
      volume: num(q["regularMarketVolume"]),
    });
  }
  if (rows.length === 0) throw new Error(`${def.label} 回應無數據`);
  return rows.slice(0, 10);
}

const VOL_DEFS = [
  { code: "VIX9D", label: "VIX9D", tenor: "9日", file: "VIX9D_History" },
  { code: "VIX", label: "VIX", tenor: "約30日", file: "VIX_History" },
  { code: "VIX3M", label: "VIX3M", tenor: "約3個月", file: "VIX3M_History" },
] as const;
const VOL_SOURCE = "Cboe 官方波幅指數歷史日線";

// Embedded real snapshot fetched 2026-12-18T13:07Z from the Cboe daily
// price CSVs above (last 30 closes per series); common date 2026-12-17.
const VOL_SNAPSHOT_HISTORY: Record<string, [string, number][]> = {
  VIX9D: [["2026-11-05",32.66],["2026-11-06",27.18],["2026-11-09",19.88],["2026-11-10",18.54],["2026-11-11",16.04],["2026-11-12",17.51],["2026-11-13",17.82],["2026-11-16",23.15],["2026-11-17",26.7],["2026-11-18",23.95],["2026-11-19",29.26],["2026-11-20",40.72],["2026-11-23",27.76],["2026-11-24",26.68],["2026-11-25",29.61],["2026-11-27",24.1],["2026-11-30",22.89],["2026-12-01",19.41],["2026-12-02",17.76],["2026-12-03",17.99],["2026-12-04",22.55],["2026-12-07",25.38],["2026-12-08",23.37],["2026-12-09",21.69],["2026-12-10",28.34],["2026-12-11",23.29],["2026-12-14",25.27],["2026-12-15",26.04],["2026-12-16",23.25],["2026-12-17",19.48]],
  VIX: [["2026-11-06",25.64],["2026-11-09",19.92],["2026-11-10",19.46],["2026-11-11",17.49],["2026-11-12",18.7],["2026-11-13",19.3],["2026-11-16",22.91],["2026-11-17",25.46],["2026-11-18",24.56],["2026-11-19",28.44],["2026-11-20",35.89],["2026-11-23",26.62],["2026-11-24",26.36],["2026-11-25",28.29],["2026-11-26",26.8],["2026-11-27",23.76],["2026-11-30",21.85],["2026-12-01",19.08],["2026-12-02",18.21],["2026-12-03",18.46],["2026-12-04",21.67],["2026-12-07",23.26],["2026-12-08",21.83],["2026-12-09",20.73],["2026-12-10",26.23],["2026-12-11",23.25],["2026-12-14",24.61],["2026-12-15",25.4],["2026-12-16",23.77],["2026-12-17",20.38]],
  VIX3M: [["2026-11-05",25.55],["2026-11-06",24.6],["2026-11-09",20.85],["2026-11-10",20.64],["2026-11-11",19.24],["2026-11-12",20.06],["2026-11-13",20.62],["2026-11-16",23.02],["2026-11-17",24.98],["2026-11-18",24.29],["2026-11-19",27.03],["2026-11-20",30.94],["2026-11-23",25.5],["2026-11-24",25.47],["2026-11-25",26.29],["2026-11-27",23.82],["2026-11-30",22.63],["2026-12-01",20.78],["2026-12-02",20.25],["2026-12-03",20.31],["2026-12-04",22.54],["2026-12-07",23.8],["2026-12-08",22.82],["2026-12-09",22.08],["2026-12-10",25.83],["2026-12-11",24.22],["2026-12-14",25.06],["2026-12-15",25.83],["2026-12-16",24.51],["2026-12-17",22.01]],
};

function buildVolatility(
  mode: "snapshot" | "live",
  fetchedAt: string,
  history: Record<string, [string, number][]>,
): LiveVolatility {
  const series = VOL_DEFS.map((def) => {
    const rows = history[def.code] ?? [];
    const last = rows[rows.length - 1];
    return {
      code: def.code,
      label: def.label,
      tenor: def.tenor,
      latestDate: last?.[0] ?? "",
      latestClose: last?.[1] ?? 0,
      history30: rows.slice(-30).map(([date, close]) => ({ date, close })),
    };
  });
  // Common-date join (engine core common_date_curve): intersect the
  // observation dates, take the latest shared one, never mix dates.
  const maps = VOL_DEFS.map(
    (def) => new Map(history[def.code] ?? []),
  );
  const first = maps[0] ?? new Map<string, number>();
  const common = [...first.keys()]
    .filter((d) => maps.every((m) => m.has(d)))
    .sort();
  const commonDate = common[common.length - 1] ?? null;
  const points = commonDate
    ? {
        VIX9D: maps[0]?.get(commonDate) ?? 0,
        VIX: maps[1]?.get(commonDate) ?? 0,
        VIX3M: maps[2]?.get(commonDate) ?? 0,
      }
    : null;
  return {
    mode,
    source: VOL_SOURCE,
    fetchedAt,
    series,
    commonDate,
    points,
    frontSlope: points ? round2(points.VIX9D - points.VIX) : null,
    backSlope: points ? round2(points.VIX3M - points.VIX) : null,
  };
}

const VOL_SNAPSHOT = buildVolatility(
  "snapshot",
  "2026-12-18T13:07:22.000Z",
  VOL_SNAPSHOT_HISTORY,
);

async function fetchVolatility(): Promise<LiveVolatility> {
  const history: Record<string, [string, number][]> = {};
  await Promise.all(
    VOL_DEFS.map(async (def) => {
      const url = `https://cdn.cboe.com/api/global/us_indices/daily_prices/${def.file}.csv`;
      const res = await fetch(url, {
        headers: { "User-Agent": BROWSER_HEADERS["User-Agent"] },
        signal: AbortSignal.timeout(20000),
      });
      if (!res.ok) throw new Error(`${def.code} HTTP ${res.status}`);
      const text = await res.text();
      const rows: [string, number][] = [];
      for (const line of text.trim().split("\n").slice(1)) {
        const parts = line.split(",");
        const datePart = parts[0]?.trim() ?? "";
        const close = Number(parts[4]);
        const m = datePart.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
        if (!m || !Number.isFinite(close)) continue;
        rows.push([`${m[3]}-${m[1]}-${m[2]}`, round2(close)]);
      }
      if (rows.length < 5) throw new Error(`${def.code} 回應無足夠數據`);
      history[def.code] = rows.slice(-60);
    }),
  );
  return buildVolatility("live", new Date().toISOString(), history);
}

import type { Ctx } from "@hatch/space-sdk";

async function readLive(
  ctx: Ctx,
): Promise<{ live: LiveResponse["live"]; volatility: LiveVolatility }> {
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.liveSnapshot)
    .where(eq(schema.liveSnapshot.id, 1));
  const row = rows[0];
  const parse = <T,>(json: string | null | undefined): T | null => {
    if (!json) return null;
    try {
      return JSON.parse(json) as T;
    } catch {
      return null;
    }
  };
  if (!row) return { live: null, volatility: VOL_SNAPSHOT };
  // A stored manual refresh older than the embedded scan snapshot must
  // not override it: after a rescan/reseed (e.g. asOf 2026-12-21) the
  // headline sentiment/indices/movers come from the newer embedded
  // snapshot until the user refreshes again.
  const scanExecutedAt = Date.parse(
    (scanData as unknown as { meta: { executedAt: string } }).meta.executedAt,
  );
  const liveStale =
    Number.isFinite(scanExecutedAt) &&
    row.refreshedAt.getTime() <= scanExecutedAt;
  return {
    live: liveStale
      ? null
      : {
          cnn: parse<LiveCnn>(row.cnnJson),
          indices: parse<LiveIndex[]>(row.indicesJson),
          movers: parse<LiveMovers>(row.moversJson),
          refreshedAt: row.refreshedAt.toISOString(),
        },
    volatility: parse<LiveVolatility>(row.volatilityJson) ?? VOL_SNAPSHOT,
  };
}

// ---- SEC EDGAR fundamentals + Form 4 insider proxy (per symbol) ----
// Lazy per-stock fetch when the detail panel opens; cached in
// fundamentals_cache (7d soft TTL, manual refresh in the panel). Direct
// EDGAR endpoints via the EdgarTools thin layer (edgar-tools-thin.ts;
// EdgarTools is Python and cannot run in this TS bundle, and this is
// not a curl worker). Form 4 is an insider-activity proxy
// only — CAN SLIM I is never derived from this payload; official I is
// the enforced I v1 13F outcome (sec13f.ts, operator decision
// 2026-12-22, promotion gate unmet).
const nullableNum = z.number().nullable();
const fundamentalsResponse = z.object({
  symbol: z.string(),
  cik: z.number().nullable(),
  entityName: z.string().nullable(),
  currency: z.string(),
  taxonomy: z.string(),
  status: z.enum(["ok", "partial", "error", "no_cik"]),
  fetchedAt: z.string(),
  fromCache: z.boolean(),
  annual: z
    .object({
      end: z.string(),
      filed: z.string(),
      form: z.string(),
      revenue: nullableNum,
      revenueYoy: nullableNum,
      grossMargin: nullableNum,
      operatingMargin: nullableNum,
      netMargin: nullableNum,
      netIncome: nullableNum,
      ocf: nullableNum,
      capex: nullableNum,
      fcf: nullableNum,
      fcfMargin: nullableNum,
      epsDiluted: nullableNum,
      roe: nullableNum,
    })
    .nullable(),
  quarter: z
    .object({
      end: z.string(),
      filed: z.string(),
      form: z.string(),
      revenue: nullableNum,
      revenueYoy: nullableNum,
      epsDiluted: nullableNum,
      epsYoy: nullableNum,
    })
    .nullable(),
  balance: z
    .object({
      end: z.string(),
      filed: z.string(),
      form: z.string(),
      cash: nullableNum,
      currentRatio: nullableNum,
      totalAssets: nullableNum,
      totalLiabilities: nullableNum,
      equity: nullableNum,
      debtToEquity: nullableNum,
    })
    .nullable(),
  insider: z
    .object({
      windowDays: z.number(),
      filingCount: z.number(),
      parsedCount: z.number(),
      latestFilingDate: z.string().nullable(),
      buys: z.object({
        txns: z.number(),
        shares: z.number(),
        value: z.number(),
      }),
      sells: z.object({
        txns: z.number(),
        shares: z.number(),
        value: z.number(),
      }),
      otherTxns: z.number(),
      codeCounts: z.record(z.string(), z.number()),
      recent: z.array(
        z.object({
          filingDate: z.string(),
          accession: z.string(),
          url: z.string(),
          ownerName: z.string().nullable(),
          officerTitle: z.string().nullable(),
          isDirector: z.boolean(),
          isOfficer: z.boolean(),
          isTenPercentOwner: z.boolean(),
          plan10b51: z.boolean(),
          transactions: z.array(
            z.object({
              date: z.string().nullable(),
              code: z.string(),
              shares: nullableNum,
              price: nullableNum,
              acquiredDisposed: z.string().nullable(),
            }),
          ),
          derivativeCount: z.number(),
        }),
      ),
    })
    .nullable(),
  errors: z.array(z.string()),
});
type FundamentalsResponse = z.infer<typeof fundamentalsResponse>;

// Fundamentals/Form 4 change only on new filings: 7d soft TTL +
// manual refresh, stale cache served on EDGAR failure (never blanked).
const FUNDAMENTALS_TTL_MS = 7 * 24 * 60 * 60 * 1000;

async function loadFundamentals(
  symbol: string,
): Promise<FundamentalsResponse> {
  const fetchedAt = new Date().toISOString();
  const cik = await resolveCik(symbol);
  if (cik === null) {
    return {
      symbol,
      cik: null,
      entityName: null,
      currency: "USD",
      taxonomy: "us-gaap",
      status: "no_cik",
      fetchedAt,
      fromCache: false,
      annual: null,
      quarter: null,
      balance: null,
      insider: null,
      errors: [`EDGAR company_tickers 找不到 ${symbol} 的 CIK`],
    };
  }
  const [fundSettled, insiderSettled] = await Promise.allSettled([
    fetchFundamentals(cik),
    fetchInsider(cik),
  ]);
  const errors: string[] = [];
  let panel: FundamentalsPanel | null = null;
  if (fundSettled.status === "fulfilled") {
    panel = fundSettled.value;
  } else {
    errors.push(`EDGAR 基本面取得失敗（${String(fundSettled.reason)}）`);
  }
  let insider: InsiderSummary | null = null;
  if (insiderSettled.status === "fulfilled") {
    insider = insiderSettled.value;
  } else {
    errors.push(`EDGAR Form 4 取得失敗（${String(insiderSettled.reason)}）`);
  }
  const hasFundamentals = Boolean(
    panel && (panel.annual || panel.quarter || panel.balance),
  );
  if (panel && !hasFundamentals) {
    errors.push("EDGAR companyfacts 無可用基本面（可能為新上市或披露格式未支援）");
  }
  const status: FundamentalsResponse["status"] =
    hasFundamentals && insider
      ? "ok"
      : hasFundamentals || insider
        ? "partial"
        : "error";
  return {
    symbol,
    cik,
    entityName: panel?.entityName ?? null,
    currency: panel?.currency ?? "USD",
    taxonomy: panel?.taxonomy ?? "us-gaap",
    status,
    fetchedAt,
    fromCache: false,
    annual: panel?.annual ?? null,
    quarter: panel?.quarter ?? null,
    balance: panel?.balance ?? null,
    insider,
    errors,
  };
}

// ---- Yahoo holders (cache-only display; scheduler-only fetching) ----
// Institutional holdings moved to the Python engine covering the whole
// market (H0-H5): SEC 13F is embedded per stock + market-wide in the
// scan payload. Yahoo holders are NEVER fetched from the UI any more —
// the engine scheduler queues them (518 over 7 days, worker not yet
// run); this panel only displays rows already in holders_cache, else
// status "unknown". Fallback/descriptive only; Yahoo never marks I —
// official I is the enforced I v1 13F outcome (sec13f.ts).
const holdersResponse = z.object({
  symbol: z.string(),
  status: z.enum(["ok", "unknown"]),
  fetchedAt: z.string(),
  fromCache: z.boolean(),
  reportDate: z.string().nullable(),
  earliestReportDate: z.string().nullable(),
  breakdown: z
    .object({
      insidersPct: nullableNum,
      institutionsPct: nullableNum,
      institutionsFloatPct: nullableNum,
      institutionsCount: nullableNum,
    })
    .nullable(),
  institutions: z.array(
    z.object({
      organization: z.string(),
      reportDate: z.string().nullable(),
      pctHeld: nullableNum,
      position: nullableNum,
      value: nullableNum,
      pctChange: nullableNum,
    }),
  ),
  errors: z.array(z.string()),
});
type HoldersResponse = z.infer<typeof holdersResponse>;

// ---- Ownership diagnostic (ownership_profile.v2, display-only) ----
// Engine-computed evidence blocks (concentration / QoQ cohort flow /
// 4Q holder trend / XBRL-denominator institutional % strict + labelled
// 8-30d approx / mandate context / N-PORT fund lens / Form 4 insider
// cluster shadow / DEF 14A full-universe dispositions / SC 13D/G
// 5%+ lens (never summed with 13F) / quality finding v2) embedded in
// ownership-data.json and served lazily per symbol. Diagnostic only:
// never gates CAN SLIM I (official I is the enforced I v1 outcome in
// sec13f.ts). No coverage-mapped N-PORT evidence yet, so mandate
// context is mandate_unknown pool-wide; the broad-book badge is a
// factual signature, never passive; 13F/N-PORT lenses non-additive.
// See ownership.ts for provenance.
const ownershipInsiderWindow = z.object({
  distinctOfficersDirectors: z.number(),
  purchases: z.number(),
  shares: z.number(),
  value: z.number(),
});
const ownershipBucket = z.object({
  managers: z.number(),
  shares: z.number(),
  pctReported: z.number(),
});
const ownershipResponse = z.object({
  symbol: z.string(),
  meta: z.object({
    version: z.string(),
    runId: z.string(),
    periodOfReport: z.string(),
    priorPeriodOfReport: z.string(),
    cutoffAt: z.string(),
    universeCount: z.number(),
    counts: z.object({
      conflict: z.number(),
      conflictLegacy: z.number(),
      computed: z.number(),
      institutionalPctKnown: z.number(),
      denominatorUnknown: z.number(),
      denominatorApprox8_30d: z.number(),
      over100Pct: z.number(),
      unknownNoCusip: z.number(),
      trend4qKnown: z.number(),
      fundLensKnown: z.number(),
      insiderKnown: z.number(),
      insiderCluster: z.number(),
      def14aParsed: z.number(),
      schedule13dgKnown: z.number(),
      schedule13dgPctParsed: z.number(),
    }),
    mandateCrosswalk: z.object({
      registrants: z.number(),
      exactName: z.number(),
      holdingsContainmentCandidate: z.number(),
      unmapped: z.number(),
      evidenceGenerated: z.number(),
    }),
    def14aDispositions: z.object({
      parsed: z.number(),
      unknown: z.number(),
      noProxyFound: z.number(),
    }),
    comparablePanelManagers: z.number(),
    mandateManagerCounts: z.record(z.string(), z.number()),
    nportEvidenceManagers: z.number(),
    trendPeriods: z.array(z.string()),
    qualityAuditStatus: z.string(),
    diagnosticOnly: z.literal(true),
    gatesCanSlimI: z.literal(false),
    note: z.string(),
    basis: z.object({
      concentration: z.string(),
      changes: z.string(),
      institutionalPct: z.string(),
      mandate: z.string(),
      trend4q: z.string(),
      fundLens: z.string(),
      insider: z.string(),
      insiderRule: z.string(),
      def14a: z.string(),
      schedule13dg: z.string(),
    }),
  }),
  profile: z.object({
    status: z.enum(["known", "unknown"]),
    reason: z.string().nullable(),
    securityId: z.string().nullable(),
    cusips: z.array(z.string()),
    flags: z.array(z.string()),
    concentration: z
      .object({
        holderCount: z.number(),
        totalReportedShares: z.number(),
        top1PctReported: z.number(),
        top5PctReported: z.number(),
        top10PctReported: z.number(),
        hhi: z.number(),
        effectiveHolders: z.number(),
        topHolders: z.array(
          z.object({
            name: z.string(),
            managerCik: z.number(),
            shares: z.number(),
            pctReported: z.number(),
            pctOutstanding: nullableNum,
            broadBookBadge: z.boolean(),
            mandateContext: z.string(),
          }),
        ),
      })
      .nullable(),
    changes: z
      .object({
        panelManagers: z.number(),
        panelHoldersPrior: z.number(),
        panelHoldersCurrent: z.number(),
        new: z.number(),
        adding: z.number(),
        trimming: z.number(),
        exit: z.number(),
        unchanged: z.number(),
        newShares: z.number(),
        addDeltaShares: z.number(),
        trimDeltaShares: z.number(),
        exitShares: z.number(),
        unchangedShares: z.number(),
        netDeltaShares: z.number(),
        deadbandPct: z.number(),
        conflictFlag: z.boolean(),
        conflictEvidence: z.object({
          upManagers: z.number(),
          downManagers: z.number(),
          activeChangers: z.number(),
          minSideShare: z.number(),
          countBalance: z.number(),
          shareFlowBalance: z.number(),
          directionDisagreement: z.boolean(),
          rule: z.string(),
        }),
      })
      .nullable(),
    denominator: z
      .object({
        status: z.enum(["known", "unknown"]),
        sharesOutstanding: nullableNum,
        concept: z.string().nullable(),
        taxonomy: z.string().nullable(),
        periodEnd: z.string().nullable(),
        filedAt: z.string().nullable(),
        accession: z.string().nullable(),
        form: z.string().nullable(),
        approximate: z.boolean(),
        ageDays: nullableNum,
        denominatorTier: z.string().nullable(),
        reason: z.string().nullable(),
        nearestFact: z
          .object({
            taxonomy: z.string(),
            concept: z.string(),
            periodEnd: z.string(),
            val: z.number(),
            filedAt: z.string(),
            note: z.string(),
          })
          .nullable(),
      })
      .nullable(),
    institutionalPct: nullableNum,
    institutionalPctApprox: nullableNum,
    mandate: z
      .object({
        buckets: z.record(z.string(), ownershipBucket),
        broadBookBadge: ownershipBucket.extend({ rule: z.string() }),
        narrowBookSignature: ownershipBucket.extend({ rule: z.string() }),
        doubleCountGuard: z.object({
          bucketShares: z.number(),
          totalReportedShares: z.number(),
          reconciles: z.boolean(),
        }),
      })
      .nullable(),
    trend4q: z
      .object({
        status: z.string(),
        holderCounts: z.array(z.number()),
        steps: z.array(z.number()),
        netChange: z.number(),
        netChangePct: nullableNum,
        directionScore: z.number(),
      })
      .nullable(),
    fundLens: z
      .object({
        status: z.string(),
        seriesCount: z.number(),
        periodEnd: z.string().nullable(),
        byMandateBucket: z.record(
          z.string(),
          z.object({
            series: z.number(),
            shares: z.number(),
            valueUsd: z.number(),
          }),
        ),
        topSeries: z.array(
          z.object({
            seriesId: z.string(),
            seriesName: z.string(),
            mandateBucket: z.string(),
            shares: z.number(),
            valueUsd: z.number(),
          }),
        ),
      })
      .nullable(),
    insider: z
      .object({
        status: z.string(),
        reason: z.string().nullable(),
        asOf: z.string().nullable(),
        cluster30d: ownershipInsiderWindow.nullable(),
        clusterSignal: z.boolean().nullable(),
        purchasesInWindow: nullableNum,
        salesInWindow: nullableNum,
        grid: z.record(z.string(), ownershipInsiderWindow).nullable(),
        shadowOnly: z.boolean(),
      })
      .nullable(),
    def14a: z
      .object({
        status: z.string(),
        reason: z.string().nullable(),
        groupShares: nullableNum,
        groupPct: nullableNum,
        filedDate: z.string().nullable(),
        accession: z.string().nullable(),
        ageDays: nullableNum,
        stale: z.boolean().nullable(),
        headlineHidden: z.boolean().nullable(),
      })
      .nullable(),
    schedule13dg: z
      .object({
        status: z.string(),
        reason: z.string().nullable(),
        filings: z.array(
          z.object({
            form: z.string(),
            accession: z.string(),
            filedDate: z.string(),
            percentOfClass: nullableNum,
            reportingPerson: z.string().nullable(),
            parseStatus: z.string(),
          }),
        ),
      })
      .nullable(),
    qualityFinding: z
      .object({
        state: z.string(),
        materialConflict: z.boolean(),
        legacyConflictFlag: z.boolean().nullable(),
        reasons: z.array(z.string()),
        minSideFlowPctReported: nullableNum,
      })
      .nullable(),
  }),
  // I challenger shadow + audit sibling (run iv2chal-a1bb48b0ef2fddc1):
  // dated pair results for the expandable 13F detail only. Shadow/audit
  // only — never gates CAN SLIM I (official I stays enforced I v1,
  // ledger = I_SHADOW_SUMMARY), no row badge/preset/CSV/live-count effect.
  challenger: z.object({
    meta: z.object({
      runId: z.string(),
      candidateId: z.string(),
      frozenV2CandidateId: z.string(),
      shadowOnly: z.literal(true),
      gatesCanSlimI: z.literal(false),
      enforced: z.literal(false),
      promotionGateMet: z.literal(false),
      scheduledCandidates: z.number(),
      formula: z.string(),
      sensitivityNote: z.string(),
      inputs: z.string(),
      panelScope: z.string(),
      cutoffAt: z.string(),
      pitLimit: z.string(),
      pairs: z.array(z.tuple([z.string(), z.string()])),
      v1Ledger: z.object({ pass: z.number(), fail: z.number(), unknown: z.number() }),
      challengerLedger: z.object({
        pass: z.number(),
        fail: z.number(),
        unknown: z.number(),
        total: z.number(),
        reconciles: z.boolean(),
      }),
      frozenV2Ledger: z.object({
        pass: z.number(),
        fail: z.number(),
        unknown: z.number(),
        total: z.number(),
        reconciles: z.boolean(),
      }),
      audit: z.object({
        onePairTotal: z.number(),
        priorPassLatestFail: z.number(),
        latestPassPriorFail: z.number(),
        v1PassV2FailTotal: z.number(),
        v1PassV2FailPriorNegative: z.number(),
        v1PassV2FailPriorPositive: z.number(),
        challengerAdmits: z.number(),
        challengerRejects: z.number(),
      }),
      sensitivityGrid: z.array(
        z.object({
          capPct: z.number(),
          pass: z.number(),
          fail: z.number(),
          unknown: z.number(),
        }),
      ),
      sensitivityMonotonicPass: z.boolean(),
    }),
    row: z.object({
      status: z.enum(["known", "unknown"]),
      reason: z.string().nullable(),
      v1: z.enum(["pass", "fail", "unknown"]),
      frozenV2: z.enum(["pass", "fail", "unknown"]),
      frozenV2Reason: z.string().nullable(),
      challenger: z.enum(["pass", "fail", "unknown"]),
      challengerReason: z.string().nullable(),
      priorGainSign: z.enum(["positive", "negative", "zero"]).nullable(),
      pairs: z.array(
        z.object({
          from: z.string(),
          to: z.string(),
          holdersFrom: nullableNum,
          holdersTo: nullableNum,
          panelManagers: nullableNum,
          gain: nullableNum,
          requiredGain: nullableNum,
          broadening: z.boolean().nullable(),
        }),
      ),
      capped: z.array(
        z.object({
          capPct: z.number(),
          outcome: z.enum(["pass", "fail", "unknown"]),
        }),
      ),
    }),
  }),
});
type OwnershipResponse = z.infer<typeof ownershipResponse>;

// ---- SEC 13F primary ownership distribution report ----
// Computed server-side from the pinned ownership run embedded in
// ownership-data.json (own-12393db3d59fd599, period 2026-09-30,
// cutoff 2026-11-30): known 514/518, unknown 4 no-CUSIP labelled
// unknown (never zero). Strict institutional % (XBRL denominator
// within 7d, n=246) and the separate labelled 8-30d approximate %
// (n=16) exclude >100% rows (20 strict / 2 approx, flagged
// denominator/reporting mismatch, never clamped) from median,
// quartiles, range and normal buckets. Replaces the old Yahoo-cache
// sample of stale cached rows; Yahoo is scheduler-only fallback in
// the per-symbol detail plus a demoted collapsed diagnostic read
// from existing cache rows only — never fetched, enqueued, sampled
// into the default distribution, or used for any median/I.
// Diagnostic only — never gates CAN SLIM I (official I is the
// enforced I v1 13F outcome), no composite score.
const distributionMetricSchema = z.object({
  n: z.number(),
  min: nullableNum,
  p25: nullableNum,
  median: nullableNum,
  p75: nullableNum,
  max: nullableNum,
  mean: nullableNum,
  eligibleN: z.number(),
  excludedOver100Count: z.number(),
  excludedOver100Symbols: z.array(z.string()),
});
const holdersDistributionSchema = z.object({
  source: z.literal("sec_13f_pinned_ownership"),
  runId: z.string(),
  periodOfReport: z.string(),
  cutoffAt: z.string(),
  poolSize: z.number(),
  knownCount: z.number(),
  unknownCount: z.number(),
  unknownSymbols: z.array(z.string()),
  coveragePct: z.number(),
  denominatorNoUsableCount: z.number(),
  metrics: z.object({
    holderCount: distributionMetricSchema,
    institutionalPctStrict: distributionMetricSchema,
    institutionalPctApprox: distributionMetricSchema,
    top10PctReported: distributionMetricSchema,
    effectiveHolders: distributionMetricSchema,
    hhi: distributionMetricSchema,
  }),
  institutionalPctBuckets: z.array(
    z.object({ label: z.string(), count: z.number() }),
  ),
  holderCountBuckets: z.array(
    z.object({ label: z.string(), count: z.number() }),
  ),
});
const holdersDistributionResponse = z.object({
  report: holdersDistributionSchema,
  yahooDiagnostic: z.object({
    cachedCount: z.number(),
    poolSize: z.number(),
    coveragePct: z.number(),
    remainingCount: z.number(),
    reportDateMin: z.string().nullable(),
    reportDateMax: z.string().nullable(),
    fetchedAtMax: z.string().nullable(),
    over100Count: z.number(),
    over100Symbols: z.array(z.string()),
    over100MaxPct: nullableNum,
  }),
  // Diagnostic summary (做 1 + 2): conflict audit checkpoint +
  // prospectus pilot. Shadow/diagnostic only, never gates I.
  diagnosticSummary: z.object({
    shadowOnly: z.literal(true),
    gatesCanSlimI: z.literal(false),
    conflictAudit: z.object({
      batchId: z.string(),
      labelled: z.number(),
      frameSize: z.number(),
      reviewers: z.literal("blinded_agent"),
      humanAdjudication: z.literal(false),
      checkpointNotValidation: z.literal(true),
      agreementRaw: z.number(),
      agreementKappa: z.number(),
      disagreements: z.number(),
      comparable: z.number(),
      insufficientEvidence: z.number(),
      materialContradiction: z.number(),
      minorDiscrepancy: z.number(),
      noContradiction: z.number(),
      precision: z.number(),
      recall: z.number(),
      weightedTp: z.number(),
      weightedFp: z.number(),
      weightedFn: z.number(),
      decision: z.literal("revise_and_reshadow"),
    }),
    prospectusPilot: z.object({
      pilotSize: z.number(),
      suspectedIndex: z.number(),
      suspectedActive: z.number(),
      supported: z.number(),
      supportedIndex: z.number(),
      supportedActive: z.number(),
      unclassified: z.number(),
      unclassifiedSeries: z.string(),
      gate: z.string(),
      gateMet: z.literal(true),
      observationPeriod: z.string(),
      cutoff: z.string(),
    }),
    // Prospectus batch 2 expansion (next 40 series, queue frozen
    // before reading): FINAL supportedFinal 26/40 — two independent
    // signoff reviewers agreed 40/40. Diagnostic only.
    prospectusBatch2: z.object({
      batchSize: z.number(),
      suspectedIndex: z.number(),
      suspectedActive: z.number(),
      supportedFinal: z.number(),
      finalSignoffPending: z.literal(false),
      signoffReviewers: z.number(),
      signoffAgreement: z.number(),
      supportedIndexDisposition: z.number(),
      supportedActiveDisposition: z.number(),
      unclassified: z.number(),
      suspectedIndexSupportedFinal: z.number(),
      suspectedIndexUnclassified: z.number(),
      suspectedActiveSupportedFinal: z.number(),
      suspectedActiveUnclassified: z.number(),
      suspectedIndexEligiblePool: z.number(),
      suspectedIndexQuota: z.number(),
      queueFrozenBeforeReading: z.literal(true),
      observationPeriod: z.string(),
      cutoff: z.string(),
    }),
  }),
});
type HoldersDistributionResponse = z.infer<typeof holdersDistributionResponse>;

const KNOWN_SYMBOLS = new Set(scanData.results.map((r) => r.symbol));

async function listSymbols(
  ctx: Ctx,
): Promise<z.infer<typeof watchlistResponse>> {
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.watchlist)
    .orderBy(asc(schema.watchlist.createdAt), asc(schema.watchlist.symbol));
  return {
    symbols: rows.map((r) => r.symbol),
    entries: rows.map((r) => ({
      symbol: r.symbol,
      addedAt: r.createdAt.toISOString(),
    })),
  };
}

async function listCompare(
  ctx: Ctx,
): Promise<Record<string, "match" | "mismatch">> {
  const rows = await ctx.db<typeof schema>().select().from(schema.finvizCompare);
  const out: Record<string, "match" | "mismatch"> = {};
  for (const r of rows) out[r.symbol] = r.status;
  return out;
}

export const Actions = {
  getScan: defineAction({
    description:
      `Returns the embedded scan snapshot (asOf 2026-12-21, 518 stocks: union of S&P 500, NASDAQ-100 and Dow Jones constituents with per-stock index membership; RS ranked within the union pool, Minervini, CAN SLIM, VCP/cup patterns, candlestick signals, chart patterns, S modes, volume ratio, 8-K flag, plus a self-computed descriptive structure summary per stock: Horizontal S/R nearest zones, TL trendlines, Multiple Top/Bottom pilot, Channel direction; plus SEC 13F QoQ comparable-panel manager count per stock as primary institutional evidence, 2026Q2->Q3, institutional ledger coverage 517/518 with I v1 ENFORCED ledger pass ${I_SHADOW_SUMMARY.pass}/fail ${I_SHADOW_SUMMARY.fail}/unknown ${I_SHADOW_SUMMARY.unknown}, current pool ${I_CURRENT_POOL.pass}/${I_CURRENT_POOL.fail}/${I_CURRENT_POOL.unknown} (ANT/MDLN joined the scan pool 2026-12-22 and are 13F-unknown per stock); the I v1 outcome IS the official CAN SLIM I in rules.I/group/status, unknown never coerced; enforced 2026-12-22 by operator decision with promotion gate UNMET (1/2 quarter pairs, 0/2 scheduled candidates), not a gate pass) plus per-stock Pattern Scan RR summary (bestActive/bestRr with entry/stop/target, descriptive level arithmetic not advice, quality is geometric fit not probability; 489/518 have a best active, 29 unknown with reason) plus sentiment (CNN Fear & Greed primary, replica v4 fallback, VIX, breadth) and rankings.`,
    request: z.object({}),
    response: scanResponse,
    async handler(): Promise<z.infer<typeof scanResponse>> {
      return SCAN_WITH_STRUCTURE as z.infer<typeof scanResponse>;
    },
  }),

  getChart: defineAction({
    description:
      "Returns the seeded 120-bar candlestick chart payload (pivot, invalidation, support/resistance zones, trendlines) for one symbol; all 518 symbols have charts.",
    request: z.object({ symbol: z.string().trim().min(1).max(12) }),
    response: chartResponse,
    async handler(_ctx, args): Promise<z.infer<typeof chartResponse>> {
      const symbol = args.symbol.toUpperCase();
      const chart = (chartsData as Record<string, unknown>)[symbol] ?? null;
      return { chart: chart as z.infer<typeof chartResponse>["chart"] };
    },
  }),

  getWeeklyCharts: defineAction({
    description:
      "Returns embedded 2-year weekly OHLCV bars (ISO-week aggregation of the engine daily bars behind the 2026-12-21 snapshot; last bar is the current week to date) for up to 30 symbols, for the screener preview charts with 10/30-week moving averages and volume.",
    request: z.object({
      symbols: z.array(z.string().trim().min(1).max(12)).min(1).max(30),
    }),
    response: weeklyChartsResponse,
    async handler(_ctx, args): Promise<z.infer<typeof weeklyChartsResponse>> {
      const all = weeklyChartsData as unknown as Record<
        string,
        z.infer<typeof weeklyBar>[]
      >;
      const charts: Record<string, z.infer<typeof weeklyBar>[]> = {};
      for (const raw of args.symbols) {
        const symbol = raw.toUpperCase();
        if (KNOWN_SYMBOLS.has(symbol) && all[symbol]) charts[symbol] = all[symbol];
      }
      return { charts };
    },
  }),

  getLive: defineAction({
    description:
      "Returns the last manually refreshed CNN Fear & Greed, index quotes and Yahoo whole-market mover lists (null if never refreshed) plus Cboe VIX9D/VIX/VIX3M market volatility (embedded snapshot before first refresh, common-date curve, descriptive only); screener data remains the snapshot.",
    request: z.object({}),
    response: liveResponse,
    async handler(ctx): Promise<LiveResponse> {
      const { live, volatility } = await readLive(ctx);
      return { live, volatility, errors: [] };
    },
  }),

  refreshLive: defineAction({
    description:
      "Manual refresh: fetches live CNN Fear & Greed, SPX/NASDAQ/DJI/VIX/DXY quotes, Yahoo whole-market movers top 10 and Cboe VIX9D/VIX/VIX3M daily history, persists them, and returns them with per-source errors; failed parts keep their previous values. Screener data is not refreshed.",
    request: z.object({}),
    response: liveResponse,
    async handler(ctx): Promise<LiveResponse> {
      const { live: previous, volatility: prevVolatility } = await readLive(ctx);
      const errors: string[] = [];
      const [cnnSettled, indexResults, moverResults, volSettled] =
        await Promise.all([
          Promise.allSettled([fetchCnn()]),
          Promise.allSettled(INDEX_DEFS.map((def) => fetchIndex(def))),
          Promise.allSettled(MOVER_DEFS.map((def) => fetchMovers(def))),
          Promise.allSettled([fetchVolatility()]),
        ]);
      const cnnResult = cnnSettled[0];
      let cnn: LiveCnn | null = previous?.cnn ?? null;
      if (cnnResult?.status === "fulfilled") {
        cnn = cnnResult.value;
      } else {
        const reason =
          cnnResult?.status === "rejected" ? String(cnnResult.reason) : "未知錯誤";
        errors.push(`CNN Fear & Greed 刷新失敗，已保留舊值（${reason}）`);
      }
      const byKey = new Map((previous?.indices ?? []).map((i) => [i.key, i]));
      let indicesUpdated = 0;
      indexResults.forEach((r, i) => {
        const def = INDEX_DEFS[i];
        if (r.status === "fulfilled") {
          byKey.set(r.value.key, r.value);
          indicesUpdated += 1;
        } else if (def) {
          errors.push(`${def.key} 刷新失敗，已保留舊值（${String(r.reason)}）`);
        }
      });
      const indices =
        byKey.size > 0
          ? INDEX_DEFS.map((d) => byKey.get(d.key)).filter(
              (i): i is LiveIndex => Boolean(i),
            )
          : null;
      // Movers: each list keeps its previous rows AND its previous
      // fetchedAt if its fetch failed (mergeMovers); only lists that
      // actually refreshed get the new timestamp.
      const prevMovers = (previous?.movers ?? null) as
        | LiveMoversPayload
        | null;
      const freshMovers: Record<
        "gainers" | "losers" | "volume",
        LiveMoverRow[] | null
      > = { gainers: null, losers: null, volume: null };
      moverResults.forEach((r, i) => {
        const def = MOVER_DEFS[i];
        if (!def) return;
        if (r.status === "fulfilled") {
          freshMovers[def.key] = r.value;
        } else {
          errors.push(
            `${def.label}刷新失敗，已保留舊值（${String(r.reason)}）`,
          );
        }
      });
      const { movers, updated: moversUpdated } = mergeMovers(
        prevMovers,
        freshMovers,
        new Date().toISOString(),
        "Yahoo Finance predefined screener",
      );
      const volResult = volSettled[0];
      let volatility = prevVolatility;
      if (volResult?.status === "fulfilled") {
        volatility = volResult.value;
      } else {
        const reason =
          volResult?.status === "rejected" ? String(volResult.reason) : "未知錯誤";
        errors.push(`Cboe 大市波幅刷新失敗，已保留舊值（${reason}）`);
      }
      const volUpdated = volResult?.status === "fulfilled";
      const cnnUpdated = cnnResult?.status === "fulfilled";
      if (!cnnUpdated && indicesUpdated === 0 && moversUpdated === 0 && !volUpdated) {
        // Total failure: keep whatever was stored, report honestly.
        return { live: previous, volatility, errors };
      }
      const refreshedAt = new Date();
      await ctx
        .db<typeof schema>()
        .insert(schema.liveSnapshot)
        .values({
          id: 1,
          cnnJson: cnn ? JSON.stringify(cnn) : null,
          indicesJson: indices ? JSON.stringify(indices) : null,
          moversJson: movers ? JSON.stringify(movers) : null,
          volatilityJson: JSON.stringify(volatility),
          refreshedAt,
        })
        .onConflictDoUpdate({
          target: schema.liveSnapshot.id,
          set: {
            cnnJson: cnn ? JSON.stringify(cnn) : null,
            indicesJson: indices ? JSON.stringify(indices) : null,
            moversJson: movers ? JSON.stringify(movers) : null,
            volatilityJson: JSON.stringify(volatility),
            refreshedAt,
          },
        });
      ctx.invalidateQueries();
      return {
        live: { cnn, indices, movers, refreshedAt: refreshedAt.toISOString() },
        volatility,
        errors,
      };
    },
  }),

  getFundamentals: defineAction({
    description:
      "Returns SEC EDGAR fundamentals (annual/quarterly revenue and EPS with YoY, gross/operating/net margins, ROE, FCF, current ratio, debt-to-equity, cash; period-duration-selected so single-quarter and year-to-date facts never mix) plus a Form 4 insider-activity proxy (180-day filing count, open-market buy/sell totals, recent filings) for one symbol. Fetched lazily from EDGAR and cached server-side for 7 days (filing/report cadence); refresh=true forces a refetch. The Form 4 proxy is insider activity only and never feeds CAN SLIM I; official I is the enforced I v1 SEC 13F outcome embedded per stock in the scan payload (operator decision 2026-12-22, promotion gate unmet).",
    request: z.object({
      symbol: z.string().trim().min(1).max(12),
      refresh: z.boolean().optional(),
    }),
    response: fundamentalsResponse,
    async handler(ctx, args): Promise<FundamentalsResponse> {
      const symbol = args.symbol.toUpperCase();
      if (!KNOWN_SYMBOLS.has(symbol)) {
        throw new Error(`未知代號：${symbol}（不在本次掃描池（標普500∪納指100∪道指30）內）`);
      }
      const db = ctx.db<typeof schema>();
      const cachedRows = await db
        .select()
        .from(schema.fundamentalsCache)
        .where(eq(schema.fundamentalsCache.symbol, symbol));
      const cachedRow = cachedRows[0];
      let cached: FundamentalsResponse | null = null;
      if (cachedRow) {
        try {
          const parsed = JSON.parse(
            cachedRow.payloadJson,
          ) as FundamentalsResponse;
          // Payload-shape guard: rows cached by an older build may
          // lack newer fields (currency/taxonomy); treat as no cache
          // rather than failing response validation.
          cached =
            typeof parsed.currency === "string" &&
            typeof parsed.taxonomy === "string"
              ? parsed
              : null;
        } catch {
          cached = null;
        }
      }
      const cacheAgeMs = cachedRow
        ? Date.now() - cachedRow.fetchedAt.getTime()
        : Infinity;
      if (cached && !args.refresh && cacheAgeMs < FUNDAMENTALS_TTL_MS) {
        return { ...cached, fromCache: true };
      }
      let fresh: FundamentalsResponse;
      try {
        fresh = await loadFundamentals(symbol);
      } catch (err) {
        // Transport-level failure (e.g. ticker map unreachable): serve
        // the stale cache if there is one, labelled with the error.
        if (cached) {
          return {
            ...cached,
            fromCache: true,
            errors: [
              ...cached.errors,
              `EDGAR 刷新失敗，已顯示快取（${String(err)}）`,
            ],
          };
        }
        return {
          symbol,
          cik: null,
          entityName: null,
          currency: "USD",
          taxonomy: "us-gaap",
          status: "error",
          fetchedAt: new Date().toISOString(),
          fromCache: false,
          annual: null,
          quarter: null,
          balance: null,
          insider: null,
          errors: [`EDGAR 取得失敗（${String(err)}）`],
        };
      }
      if (fresh.status === "error" && cached) {
        return {
          ...cached,
          fromCache: true,
          errors: [...fresh.errors, "已顯示上次成功取得的快取"],
        };
      }
      if (fresh.status !== "error") {
        await db
          .insert(schema.fundamentalsCache)
          .values({
            symbol,
            cik: fresh.cik,
            payloadJson: JSON.stringify(fresh),
            fetchedAt: new Date(fresh.fetchedAt),
          })
          .onConflictDoUpdate({
            target: schema.fundamentalsCache.symbol,
            set: {
              cik: fresh.cik,
              payloadJson: JSON.stringify(fresh),
              fetchedAt: new Date(fresh.fetchedAt),
            },
          });
        ctx.invalidateQueries();
      }
      return fresh;
    },
  }),

  getHolders: defineAction({
    description:
      "Returns cached Yahoo Finance holders for one symbol if a scheduler-produced row already exists (majorHoldersBreakdown + top institutionOwnership holders with quarterly reportDate); otherwise status unknown with empty holders. NEVER fetches Yahoo: institutional holdings are computed by the Python engine market-wide (SEC 13F embedded in the scan payload, primary) and Yahoo fetching is scheduler-only in the engine. Fallback/descriptive only; Yahoo never marks I — official I is the enforced I v1 SEC 13F outcome.",
    request: z.object({
      symbol: z.string().trim().min(1).max(12),
    }),
    response: holdersResponse,
    async handler(ctx, args): Promise<HoldersResponse> {
      const symbol = args.symbol.toUpperCase();
      if (!KNOWN_SYMBOLS.has(symbol)) {
        throw new Error(`未知代號：${symbol}（不在本次掃描池（標普500∪納指100∪道指30）內）`);
      }
      const rows = await ctx
        .db<typeof schema>()
        .select()
        .from(schema.holdersCache)
        .where(eq(schema.holdersCache.symbol, symbol));
      const row = rows[0];
      if (row) {
        try {
          const parsed = JSON.parse(row.payloadJson) as HoldersResponse;
          if (parsed.status === "ok" && Array.isArray(parsed.institutions)) {
            return { ...parsed, fromCache: true };
          }
        } catch {
          // Unparseable cache row falls through to unknown.
        }
      }
      return {
        symbol,
        status: "unknown",
        fetchedAt: new Date().toISOString(),
        fromCache: false,
        reportDate: null,
        earliestReportDate: null,
        breakdown: null,
        institutions: [],
        errors: [],
      };
    },
  }),

  getPatternScan: defineAction({
    description:
      "Returns Pattern Scan grid counts per pattern type (65 tiles incl. zero-hit cup-handle, island-reversal, horn-bottom, BARR-top and complex head-and-shoulders detectors, kept discoverable; Phase A pennant/diamond/horns, Phase B harmonics ABCD/Gartley/Bat/Butterfly/Crab, Phase C Wolfe/BARR/scallop/broadening subtypes/complex) for one timeframe (daily/weekly/monthly from daily bars, incomplete final period excluded; 1H/4H return unavailable_no_source with zero counts — no intraday source connected, nothing fabricated), filtered by status (all/forming/just_breakout/confirmed/extended/expired) and minimum geometric-fit quality (0-100 fit, NOT a win probability); when a pattern is given, also returns its matching stocks with trigger/stop/target/entry and descriptive RR (level arithmetic, not advice; RR unknown carries a reason). Engine muse.pattern_engine.v1 / muse.chart_patterns.v4 asOf 2026-12-21, 518 stocks, detectors unvalidated, counts are overlapping signal counts.",
    request: z.object({
      timeframe: z.enum(["daily", "weekly", "monthly", "1H", "4H"]),
      status: z.enum(["all", "forming", "just_breakout", "confirmed", "extended", "expired"]),
      minQuality: z.number().min(0).max(100),
      pattern: z.string().trim().max(48).nullable(),
    }),
    response: z.object({
      asOf: z.string(),
      version: z.string(),
      universeCount: z.number(),
      stocksWithBestActive: z.number(),
      intradayNote: z.string(),
      unavailable: z.boolean(),
      totalSignals: z.number(),
      counts: z.array(
        z.object({
          pattern: z.string(),
          nameZh: z.string(),
          direction: z.string(),
          count: z.number(),
        }),
      ),
      stocks: z.array(patternEntrySchema.extend({ symbol: z.string() })),
    }),
    async handler(_ctx, args) {
      const r = patternScan(args);
      return {
        asOf: PATTERN_SCAN_META.asOf,
        version: PATTERN_SCAN_META.version,
        universeCount: PATTERN_SCAN_META.universeCount,
        stocksWithBestActive: PATTERN_SCAN_META.stocksWithBestActive,
        intradayNote: PATTERN_SCAN_META.intradayNote,
        ...r,
      };
    },
  }),

  getStockPatterns: defineAction({
    description:
      "Returns all Pattern Scan patterns for one symbol across daily/weekly/monthly (status5, geometric-fit quality 0-100 not probability, trigger/stop/measured target, descriptive RR with entry and unknown reason when RR cannot be computed) plus bestActive (active pattern with known RR ranked status/quality/RR) and bestRr (max-RR active pattern) summaries; unknownReason when no active pattern has a known RR. Descriptive geometry only, detectors unvalidated, not advice. 1H/4H unavailable (no intraday source).",
    request: z.object({ symbol: z.string().trim().min(1).max(12) }),
    response: z.object({
      symbol: z.string(),
      asOf: z.string(),
      version: z.string(),
      bestActive: patternEntrySchema.nullable(),
      bestRr: patternEntrySchema.nullable(),
      unknownReason: z.string().nullable(),
      timeframes: z.object({
        daily: z.array(patternEntrySchema),
        weekly: z.array(patternEntrySchema),
        monthly: z.array(patternEntrySchema),
      }),
    }),
    async handler(_ctx, args) {
      return {
        ...stockPatterns(args.symbol.toUpperCase()),
        asOf: PATTERN_SCAN_META.asOf,
        version: PATTERN_SCAN_META.version,
      };
    },
  }),

  getHoldersDistribution: defineAction({
    description:
      `Returns the SEC 13F primary ownership distribution computed server-side from the embedded pinned ownership run (own-12393db3d59fd599, period 2026-09-30, cutoff 2026-11-30), replacing the old Yahoo-cache sample: coverage known 514/518 (99.2%), unknown 4 no-CUSIP (ANT/MDLN/SYY/VYLR) labelled unknown never zero; median/quartiles/range for holder count (n=514), strict institutional % with XBRL denominator within 7 days (eligible n=246, 20 rows over 100% flagged as denominator/reporting mismatch and excluded from stats and normal buckets, never clamped, shown only in a separate flagged bucket), separate labelled 8-30 day approximate institutional % (eligible n=16, 2 over-100% excluded the same way; 252 known rows have no usable denominator), top-10 % of reported shares (n=514, not of outstanding), effective holders and HHI; strict-% and holder-count buckets. Yahoo holders are scheduler-only fallback in the per-symbol detail plus a demoted collapsed diagnostic summarising existing cache rows only (cached count/coverage, report-date range, last retrieval, over-100% count shown as received unclipped inside that diagnostic only, labelled stale fallback; never canonical, never in any median or I, never in screener/export defaults); reading it fetches nothing and enqueues no scheduler job. Diagnostic only: no stock is marked I pass from this report (official I is the enforced I v1 SEC 13F outcome) and no composite score is computed. Also returns a diagnosticSummary sibling (做 1 + 2, shadow/diagnostic only): conflict audit checkpoint batch audit30-880cff087cbc — 30-case blinded batch from the frozen 120 frame labelled by two blinded AGENT reviewers, not human adjudication, checkpoint not validation; agreement raw/kappa 1.00, comparable 21/insufficient 9, material 5/minor 12/no-contradiction 4; weighted to frame precision 0.345 (tp 10/fp 19), recall 1.00 (fn 0); decision revise_and_reshadow. And prospectus mandate pilot — 10 series (5 suspected index + 5 suspected active), prospectus language only, two signoffs each; supported 9/10 (5 index, 4 active, 1 unclassified New Perspective Fund with no explicit mandate language), gate >=8/10 PASSED; no manager mandate inferred, no pool-wide label applied. Plus prospectus batch 2 expansion — next 40 series (12 suspected index, pool exhausted 12/17 vs 20 quota, + 28 suspected active), queue frozen before reading; FINAL supportedFinal 26/40 (suspected index 10/12, suspected active 16/28; dispositions 9 supported_index / 17 supported_active / 14 unclassified), two independent signoff reviewers agreed 40/40 so labelled final, not pre-signoff; no aggregate gate, no manager mandate inferred. None changes I v1 (ledger ${I_SHADOW_SUMMARY.pass}/${I_SHADOW_SUMMARY.fail}/${I_SHADOW_SUMMARY.unknown}), any badge/preset/export or live count.`,
    request: z.object({}),
    response: holdersDistributionResponse,
    async handler(ctx): Promise<HoldersDistributionResponse> {
      const cached = await ctx
        .db<typeof schema>()
        .select()
        .from(schema.holdersCache);
      const rows: YahooDiagnosticRow[] = [];
      for (const row of cached) {
        if (!KNOWN_SYMBOLS.has(row.symbol)) continue;
        try {
          const parsed = JSON.parse(row.payloadJson) as HoldersResponse;
          if (parsed.status !== "ok" || !Array.isArray(parsed.institutions)) {
            continue;
          }
          rows.push({
            symbol: row.symbol,
            fetchedAt: row.fetchedAt.toISOString(),
            reportDate: parsed.reportDate,
            institutionsPct: parsed.breakdown?.institutionsPct ?? null,
          });
        } catch {
          // Unparseable cache row: excluded from the diagnostic.
        }
      }
      return {
        report: ownershipDistributionReport(),
        yahooDiagnostic: summarizeYahooFallbackDiagnostic(
          rows,
          scanData.results.length,
        ),
        diagnosticSummary: DIAGNOSTIC_SUMMARY,
      };
    },
  }),

  getOwnership: defineAction({
    description:
      `Returns the embedded ownership diagnostic (ownership_profile.v2, engine run own-12393db3d59fd599, R1-R8 commit 34ced43, SEC 13F period 2026-09-30 vs 2026-06-30, cutoff 2026-11-30) for one symbol: concentration (holder count, top1/5/10 % of reported shares, HHI, effective holders, top-10 holders with broad-book badge), QoQ cohort flow (new/adding/trimming/exit/unchanged + legacy conflict flag with evidence), 4-quarter holder-count trend with direction score, institutional % against an XBRL shares-outstanding denominator with provenance (strict ≤7d for 246 tickers, separate labelled 8-30d approximate % for +16, unknown with reason + nearest-fact note otherwise; >100% flagged, never clamped), mandate-context buckets (all mandate_unknown — R1 series-manager crosswalk exact_name 6 / holdings_containment_candidate 7 / unmapped 1,235 of 1,248 registrants, mandate evidence generated 0, no label fabricated; broad-book badge is never passive), N-PORT fund lens (series count, index_tracking vs unclassified buckets, top series; non-additive with 13F, never sum the lenses), Form 4 insider cluster30d shadow signal with purchases/sales, DEF 14A directors+officers group ownership full-universe dispositions (parsed 321 / unknown 179 / no_proxy_found 18; 320 parsed among the 514 ownership-known tickers), SC 13D/G latest 5%+ beneficial-ownership filings as a separate lens never summed with 13F (known 496, percent-of-class parsed 354; reporting person / percent unknown when not parsed), and quality finding v2 material-conflict flag with reasons (20 material vs 498 legacy). ANT/MDLN/SYY/VYLR are unknown (no CUSIP/FIGI mapping). Diagnostic only: never gates CAN SLIM I, whose official outcome is the enforced I v1 in the scan payload. Also returns a challenger sibling (I challenger shadow + audit, engine run iv2chal-a1bb48b0ef2fddc1) for the expandable 13F detail only: candidate i.broadening_latest_prior_positive.v2c (latest pair 2026-06-30->2026-09-30 full v1 broadening AND prior pair 2026-03-31->2026-06-30 gain>0; latest slice pass 67/fail 446/unknown 5) and frozen v2 i.broadening_persistence.v2 (full broadening both pairs; pass 40/fail 473/unknown 5), per-symbol dated pair holder counts/gain vs required gain/prior gain sign/outcomes+reasons, capped sensitivity {0,1,2,3,5}% outcomes (pool pass 67/60/53/50/40 monotonic, diagnostic-only, no cherry-pick), audit counts (one-pair 170 = 117 prior-pass/latest-fail + 53 latest-pass/prior-fail; v1-pass->v2-fail 52 = 25 prior negative + 27 positive below hurdle, challenger admits 27 rejects 25). Shadow/audit only: never gates I (official I remains enforced I v1 unchanged, ledger ${I_SHADOW_SUMMARY.pass}/${I_SHADOW_SUMMARY.fail}/${I_SHADOW_SUMMARY.unknown}), no row badge, preset condition, CSV/export or live CAN SLIM count effect; single aggregate cutoff 2026-11-30, not PIT evaluation pairs; unknown never coerced (ANT/MDLN not in shadow universe).`,
    request: z.object({ symbol: z.string().trim().min(1).max(12) }),
    response: ownershipResponse,
    async handler(_ctx, args): Promise<OwnershipResponse> {
      const symbol = args.symbol.toUpperCase();
      if (!KNOWN_SYMBOLS.has(symbol)) {
        throw new Error(`未知代號：${symbol}（不在本次掃描池（標普500∪納指100∪道指30）內）`);
      }
      return {
        symbol,
        meta: OWNERSHIP_META,
        profile: ownershipFor(symbol),
        challenger: { meta: CHALLENGER_META, row: challengerFor(symbol) },
      };
    },
  }),

  listWatchlist: defineAction({
    description: "Lists the user's saved watchlist symbols, oldest first.",
    request: z.object({}),
    response: watchlistResponse,
    async handler(ctx): Promise<z.infer<typeof watchlistResponse>> {
      return listSymbols(ctx);
    },
  }),

  setWatchlist: defineAction({
    description:
      "Adds or removes one symbol from the user's saved watchlist and returns the updated list.",
    request: z.object({
      symbol: z.string().trim().min(1).max(12),
      watched: z.boolean(),
    }),
    response: watchlistResponse,
    async handler(ctx, args): Promise<z.infer<typeof watchlistResponse>> {
      const symbol = args.symbol.toUpperCase();
      if (!KNOWN_SYMBOLS.has(symbol)) {
        throw new Error(`未知代號：${symbol}（不在本次掃描池（標普500∪納指100∪道指30）內）`);
      }
      const db = ctx.db<typeof schema>();
      if (args.watched) {
        await db
          .insert(schema.watchlist)
          .values({ symbol })
          .onConflictDoNothing();
      } else {
        await db
          .delete(schema.watchlist)
          .where(eq(schema.watchlist.symbol, symbol));
      }
      ctx.invalidateQueries();
      return listSymbols(ctx);
    },
  }),
  listFinvizCompare: defineAction({
    description:
      "Lists the user's saved per-symbol Finviz manual-compare statuses (match/mismatch; absent = unchecked).",
    request: z.object({}),
    response: compareResponse,
    async handler(ctx): Promise<z.infer<typeof compareResponse>> {
      return { statuses: await listCompare(ctx) };
    },
  }),

  setFinvizCompare: defineAction({
    description:
      "Sets one symbol's Finviz manual-compare status (unchecked clears it) and returns all saved statuses.",
    request: z.object({
      symbol: z.string().trim().min(1).max(12),
      status: compareStatus,
    }),
    response: compareResponse,
    async handler(ctx, args): Promise<z.infer<typeof compareResponse>> {
      const symbol = args.symbol.toUpperCase();
      if (!KNOWN_SYMBOLS.has(symbol)) {
        throw new Error(`未知代號：${symbol}（不在本次掃描池（標普500∪納指100∪道指30）內）`);
      }
      const db = ctx.db<typeof schema>();
      if (args.status === "unchecked") {
        await db
          .delete(schema.finvizCompare)
          .where(eq(schema.finvizCompare.symbol, symbol));
      } else {
        await db
          .insert(schema.finvizCompare)
          .values({ symbol, status: args.status, updatedAt: new Date() })
          .onConflictDoUpdate({
            target: schema.finvizCompare.symbol,
            set: { status: args.status, updatedAt: new Date() },
          });
      }
      ctx.invalidateQueries();
      return { statuses: await listCompare(ctx) };
    },
  }),
} satisfies ActionsModule;
