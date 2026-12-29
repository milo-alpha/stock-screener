// Single pattern projection for the panel (staged-merge refactor).
//
// Every pattern count the panel shows — overview tiles, the 形態偵測
// summary, the Pattern Scan (chart_patterns.v4) grid + drilldown, and
// the 自上次掃描變化 current-side counts — is derived here from ONE
// projected signal list built from the scan rows. No other client
// module counts pattern signals or aliases pattern statuses.
//
// Canonical status vocabularies (one per detector family, defined
// only here; VCP vocabulary frozen by docs/pattern-counting-contract.md
// muse.pattern_counting.v1, mirrored from the engine):
// - VCP／杯柄 (pat.state): canonical is the ENGINE vocabulary
//   (candidate / weak_breakout / confirmed / ...). The panel filter
//   invented "confirmed_breakout" and then accepted both spellings
//   everywhere — that dual acceptance is removed. Legacy spellings
//   ("confirmed_breakout", "weak") are accepted on INPUT only
//   (saved strategies, raw-keyed records) and canonicalized exactly
//   once, in canonicalPatState below. Nothing emits them.
// - Chart primary/secondary (chartPat): "extended" is canonical for
//   confirmed-but->5%-past-trigger, derived in canonicalChartStatus.
// - Pattern Scan v4 (status5): forming / just_breakout / confirmed /
//   extended / expired, as emitted.
//
// Units: every count carries its unit. 檔 = distinct stocks,
// 訊號 = signal instances (detectors overlap, one stock can carry
// many). A count without a unit is a bug this module exists to kill.
//
// v4 labelling: chart_patterns.v4 signals are SHADOW — descriptive,
// unvalidated, never gating Minervini/CAN SLIM and never advice.
// Expired/invalidated signals are QUARANTINED: kept visible and
// labelled, excluded from every active count, never silently dropped
// or coerced into an active state.

export type CountUnit = "檔" | "訊號" | "項";

export interface UnitCount {
  count: number;
  unit: CountUnit;
  /** Signal ids (unit 訊號） or symbols (unit 檔） behind the count. */
  ids: string[];
}

/** "5 檔" / "12 個訊號" / "3 項" — the only count formatter. */
export function formatCount(c: UnitCount): string {
  return c.unit === "訊號" ? `${c.count} 個訊號` : `${c.count} ${c.unit}`;
}

const unitCount = (unit: CountUnit, ids: string[]): UnitCount => ({
  count: ids.length,
  unit,
  ids,
});
const stockCount = (symbols: Iterable<string>): UnitCount =>
  unitCount("檔", [...new Set(symbols)]);

// ---- Canonical VCP／杯柄 status -------------------------------------

export type PatState =
  | "candidate"
  | "weak_breakout"
  | "confirmed"
  | "extended"
  | "similar_not_uptrend"
  | "invalidated"
  | "expired"
  | "no_setup"
  | "insufficient_data";

/** Any input spelling -> canonical (engine) state. The ONLY
 *  aliasing site: legacy panel "confirmed_breakout" -> "confirmed",
 *  legacy "weak" -> "weak_breakout". Unknown values pass through
 *  unchanged so a new engine state stays visible, never coerced. */
export function canonicalPatState(
  raw: string | null | undefined,
): PatState | (string & {}) {
  switch (raw) {
    case "confirmed_breakout":
      return "confirmed";
    case "weak":
      return "weak_breakout";
    default:
      return raw ?? "no_setup";
  }
}

export const PAT_STATE_ZH: Record<PatState, string> = {
  candidate: "候選",
  weak_breakout: "弱量突破",
  confirmed: "確認突破",
  extended: "已延伸",
  similar_not_uptrend: "結構相似・未處上升趨勢",
  invalidated: "已失效",
  expired: "已過期",
  no_setup: "無形態",
  insufficient_data: "數據不足",
};

/** Condition options for pat_state, in display order. */
export const PAT_STATE_OPTIONS: [PatState, string][] = [
  ["candidate", PAT_STATE_ZH.candidate],
  ["weak_breakout", PAT_STATE_ZH.weak_breakout],
  ["confirmed", PAT_STATE_ZH.confirmed],
  ["extended", PAT_STATE_ZH.extended],
  ["similar_not_uptrend", PAT_STATE_ZH.similar_not_uptrend],
  ["invalidated", PAT_STATE_ZH.invalidated],
  ["expired", PAT_STATE_ZH.expired],
  ["no_setup", PAT_STATE_ZH.no_setup],
  ["insufficient_data", PAT_STATE_ZH.insufficient_data],
];

export const patStateZh = (raw: string | null | undefined): string => {
  const s = canonicalPatState(raw);
  return PAT_STATE_ZH[s as PatState] ?? s;
};

/** Active = candidate / weak breakout / confirmed breakout. */
export const PAT_ACTIVE_STATES: PatState[] = [
  "candidate",
  "weak_breakout",
  "confirmed",
];
export const isActivePatState = (raw: string | null | undefined): boolean =>
  PAT_ACTIVE_STATES.includes(canonicalPatState(raw) as PatState);

export type PatFamily = "VCP" | "CUP";
export const patFamily = (
  pattern: string | null | undefined,
): PatFamily | null =>
  pattern === "VCP" ? "VCP" : pattern?.includes("CUP") ? "CUP" : null;

/** Sum a raw-state-keyed record (e.g. meta.patternEvents.byState,
 *  keyed by engine spelling) under one canonical state. */
export function countByCanonicalPatState(
  byRawState: Record<string, number> | null | undefined,
  state: PatState,
): number {
  if (!byRawState) return 0;
  return Object.entries(byRawState)
    .filter(([raw]) => canonicalPatState(raw) === state)
    .reduce((a, [, n]) => a + n, 0);
}

// ---- Canonical chart-pattern status ---------------------------------

export type ChartStatus =
  | "candidate"
  | "confirmed"
  | "extended"
  | "invalidated"
  | "similar_not_uptrend";

/** Confirmed but >5% past trigger is canonically "extended", split
 *  from a fresh confirmation everywhere (badge, condition, counts). */
export function canonicalChartStatus(
  status: string,
  extended: boolean,
): ChartStatus | (string & {}) {
  return extended && status === "confirmed" ? "extended" : status;
}

export const CHART_STATUS_ZH: Record<ChartStatus, string> = {
  candidate: "候選",
  confirmed: "已確認（未延伸）",
  extended: "已延伸（確認後 >5%）",
  invalidated: "已失效",
  similar_not_uptrend: "結構相似・未處上升趨勢",
};

export const CHART_STATUS_OPTIONS: [ChartStatus, string][] = [
  ["candidate", CHART_STATUS_ZH.candidate],
  ["confirmed", CHART_STATUS_ZH.confirmed],
  ["extended", CHART_STATUS_ZH.extended],
  ["invalidated", CHART_STATUS_ZH.invalidated],
  ["similar_not_uptrend", CHART_STATUS_ZH.similar_not_uptrend],
];

// ---- Pattern Scan v4 status (status5) -------------------------------

export type PsStatus =
  | "forming"
  | "just_breakout"
  | "confirmed"
  | "extended"
  | "expired";

export const PS_STATUS_ZH: Record<string, string> = {
  forming: "形成中",
  just_breakout: "剛突破",
  confirmed: "已確認",
  extended: "已延伸",
  expired: "已失效／過期",
};

export const PS_STATUS_OPTIONS: [PsStatus, string][] = [
  ["forming", PS_STATUS_ZH.forming as string],
  ["just_breakout", PS_STATUS_ZH.just_breakout as string],
  ["confirmed", PS_STATUS_ZH.confirmed as string],
  ["extended", PS_STATUS_ZH.extended as string],
  ["expired", PS_STATUS_ZH.expired as string],
];

/** Active v4 statuses (best-active eligibility, before the RR rule). */
export const PS_ACTIVE_STATUSES: PsStatus[] = [
  "forming",
  "just_breakout",
  "confirmed",
];

export const PS_TIMEFRAME_ZH: Record<string, string> = {
  daily: "日線",
  weekly: "週線",
  monthly: "月線",
  "1H": "1H",
  "4H": "4H",
};

/** v4 shadow/quarantine labelling, one wording for every surface. */
export const PATTERN_SCAN_V4 = {
  version: "muse.chart_patterns.v4",
  engine: "muse.pattern_engine.v1",
  /** Badge text: v4 is shadow (descriptive, unvalidated, non-gating). */
  shadowLabel: "v4 shadow · 未驗證 · 非買入建議",
  shadowNote:
    "圖表形態 v4 計數係 staged merge 嘅 shadow：同 legacy 圖表主形態（muse.chart_patterns.v2，仍係上方摘要嘅 active headline）對照，cutover 前唔取代 active 數字；描述性偵測、未經前向驗證，唔入 Minervini／CAN SLIM gate，唔係買入建議。唔同 source version 嘅計數唔相加。",
  /** Chip for quarantined (expired/invalidated) signals. */
  quarantineLabel: "quarantine 已失效／隔離",
  quarantineNote:
    "已失效／過期訊號 quarantine 隔離顯示：照列出嚟唔隱藏，但唔計入 active／best RR 等活躍計數。",
} as const;

// ---- The one signal list --------------------------------------------

export type SignalSource = "pat" | "chart" | "candle" | "pattern_scan_v4";
export type SignalDisposition = "counted" | "quarantined";

export interface ProjectedSignal {
  /** Stable id: source:symbol:pattern:status:timeframe:index. */
  id: string;
  symbol: string;
  source: SignalSource;
  pattern: string | null;
  family: PatFamily | null;
  /** Canonical status for the source family. */
  status: string;
  direction: string | null;
  timeframe: string | null;
  quality: number | null;
  /** Candle bias / v4 RR, where the source carries them. */
  bias: string | null;
  rr: number | null;
  /** Chart signals only: primary vs secondary instance. */
  primary: boolean;
  rsRating: number | null;
  /** Source version travels with every count (counting contract):
   *  muse.patterns.v1 / muse.chart_patterns.v2 / muse.candle.v2 /
   *  muse.chart_patterns.v4. Counts across versions never sum. */
  sourceVersion: string;
  /** v4 signals are shadow; other families are the standing detectors. */
  shadow: boolean;
  /** Quarantined = expired/invalidated: visible, never active-counted. */
  disposition: SignalDisposition;
  /** VCP/cup trend gate (daily): pass | similar_not_uptrend | null.
   *  status5 alone drops this — a similar_not_uptrend VCP reads
   *  forming/just_breakout in v4, which is how the grid appeared to
   *  contradict the VCP tile. Carried on every v4 VCP/cup signal. */
  trendGate: string | null;
  /** Engine pat state behind a v4 VCP/cup entry (legacy_state). */
  legacyState: string | null;
}

/** Structural row input: the scan payload rows satisfy this as-is. */
export interface ProjectionRow {
  symbol: string;
  rs?: { rating: number } | null;
  pat: { pattern: string | null; state: string };
  chartPat: {
    primary: {
      pattern: string;
      status: string;
      extended: boolean;
      direction: string;
    } | null;
    secondary: {
      pattern: string;
      status: string;
      extended: boolean;
      direction: string;
    }[];
  };
  candle: {
    signals: { key: string; bias: string; direction: string }[];
  };
  patternScan: {
    entries?: {
      pattern: string;
      direction: string;
      status5: string;
      quality: number;
      timeframe: string;
      rr: number | null;
      trendGate?: string | null;
      legacyState?: string | null;
    }[];
  };
}

const QUARANTINE_STATUSES = new Set(["expired", "invalidated"]);
const dispositionOf = (status: string): SignalDisposition =>
  QUARANTINE_STATUSES.has(status) ? "quarantined" : "counted";

/** Project scan rows into the single signal list every pattern count
 *  derives from. One pat signal per stock (incl. no_setup, so pat
 *  counts partition the universe), chart primary+secondary, every
 *  candle signal, every v4 entry (daily/weekly/monthly). */
export function projectPatternSignals(
  rows: ProjectionRow[],
): ProjectedSignal[] {
  const out: ProjectedSignal[] = [];
  for (const r of rows) {
    const rsRating = r.rs?.rating ?? null;
    const patStatus = canonicalPatState(r.pat.state);
    out.push({
      id: `pat:${r.symbol}:${r.pat.pattern ?? "none"}:${patStatus}::0`,
      symbol: r.symbol,
      source: "pat",
      sourceVersion: "muse.patterns.v1",
      pattern: r.pat.pattern,
      family: patFamily(r.pat.pattern),
      status: patStatus,
      direction: null,
      timeframe: null,
      quality: null,
      bias: null,
      rr: null,
      primary: true,
      rsRating,
      shadow: false,
      disposition: dispositionOf(patStatus),
      trendGate: null,
      legacyState: patStatus,
    });
    const chartPats = r.chartPat.primary
      ? [
          { p: r.chartPat.primary, primary: true },
          ...r.chartPat.secondary.map((p) => ({ p, primary: false })),
        ]
      : r.chartPat.secondary.map((p) => ({ p, primary: false }));
    chartPats.forEach(({ p, primary }, i) => {
      const status = canonicalChartStatus(p.status, p.extended);
      out.push({
        id: `chart:${r.symbol}:${p.pattern}:${status}::${i}`,
        symbol: r.symbol,
        source: "chart",
      sourceVersion: "muse.chart_patterns.v2",
        pattern: p.pattern,
        family: null,
        status,
        direction: p.direction,
        timeframe: null,
        quality: null,
        bias: null,
        rr: null,
        primary,
        rsRating,
        shadow: false,
        disposition: dispositionOf(status),
        trendGate: null,
        legacyState: null,
      });
    });
    r.candle.signals.forEach((g, i) => {
      out.push({
        id: `candle:${r.symbol}:${g.key}:${g.bias}::${i}`,
        symbol: r.symbol,
        source: "candle",
      sourceVersion: "muse.candle.v2",
        pattern: g.key,
        family: null,
        status: g.bias,
        direction: g.direction,
        timeframe: null,
        quality: null,
        bias: g.bias,
        rr: null,
        primary: true,
        rsRating,
        shadow: false,
        disposition: "counted",
        trendGate: null,
        legacyState: null,
      });
    });
    (r.patternScan.entries ?? []).forEach((e, i) => {
      out.push({
        id: `pattern_scan_v4:${r.symbol}:${e.pattern}:${e.status5}:${e.timeframe}:${i}`,
        symbol: r.symbol,
        source: "pattern_scan_v4",
      sourceVersion: "muse.chart_patterns.v4",
        pattern: e.pattern,
        family: patFamily(e.pattern),
        status: e.status5,
        direction: e.direction,
        timeframe: e.timeframe,
        quality: e.quality,
        bias: null,
        rr: e.rr,
        primary: true,
        rsRating,
        shadow: true,
        disposition: dispositionOf(e.status5),
        trendGate: e.trendGate ?? null,
        legacyState: e.legacyState ?? null,
      });
    });
  }
  return out;
}

// ---- Overview tiles + 形態偵測 summary --------------------------------

export interface PatternSummary {
  /** Overview tile: VCP candidate/weak/confirmed （檔）. */
  vcpActive: UnitCount;
  /** Overview tile: cup candidates only （檔）. */
  cupCandidate: UnitCount;
  /** 只看形態候選／突破： any-family active pat state （檔）. */
  patternActive: UnitCount;
  vcpCandidate: UnitCount;
  /** VCP candidate symbols, RS desc (summary label detail). */
  vcpCandidateSymbols: string[];
  /** Any-family confirmed breakout （檔）. */
  confirmed: UnitCount;
  weak: UnitCount;
  similar: UnitCount;
  /** VCP/cup invalidated + extended: summary partition must sum to
   *  the universe (previously omitted -> cells summed to 514/518). */
  patInvalidated: UnitCount;
  patExtended: UnitCount;
  noSetup: UnitCount;
  patInsufficient: UnitCount;
  /** Stocks carrying >=1 candle signal （檔） vs the signals （訊號）:
   *  the two units the old summary conflated under one label. */
  candleStocks: UnitCount;
  candleSignals: UnitCount;
  bullCandleStocks: UnitCount;
  bearCandleStocks: UnitCount;
  /** Chart PRIMARY candidate / confirmed-incl-extended / fresh
   *  confirmed / extended （檔 each; one primary per stock). */
  chartCandidate: UnitCount;
  chartConfirmedInclExtended: UnitCount;
  chartConfirmedFresh: UnitCount;
  chartExtended: UnitCount;
  /** Active pat OR chart-primary candidate, distinct stocks （檔）. */
  patternCandidateStocks: UnitCount;
  /** v4 shadow: stocks with an active v4 signal carrying known RR
   *  (best-active eligibility), distinct stocks （檔）. */
  v4StocksWithBestActive: UnitCount;
  /** v4 quarantined (expired) signals, all timeframes （訊號）. */
  v4Quarantined: UnitCount;
}

export function summarizePatterns(
  signals: ProjectedSignal[],
): PatternSummary {
  const pat = signals.filter((s) => s.source === "pat");
  const patWhere = (pred: (s: ProjectedSignal) => boolean) =>
    stockCount(pat.filter(pred).map((s) => s.symbol));
  const active = (s: ProjectedSignal) => isActivePatState(s.status);
  const vcpCandidates = pat
    .filter((s) => s.family === "VCP" && s.status === "candidate")
    .sort(
      (a, b) =>
        (b.rsRating ?? -1) - (a.rsRating ?? -1) ||
        a.symbol.localeCompare(b.symbol),
    );
  const chartPrimary = signals.filter(
    (s) => s.source === "chart" && s.primary,
  );
  const chartWhere = (pred: (s: ProjectedSignal) => boolean) =>
    stockCount(chartPrimary.filter(pred).map((s) => s.symbol));
  const candle = signals.filter((s) => s.source === "candle");
  const v4 = signals.filter((s) => s.source === "pattern_scan_v4");
  return {
    vcpActive: patWhere((s) => s.family === "VCP" && active(s)),
    cupCandidate: patWhere(
      (s) => s.family === "CUP" && s.status === "candidate",
    ),
    patternActive: patWhere(active),
    vcpCandidate: stockCount(vcpCandidates.map((s) => s.symbol)),
    vcpCandidateSymbols: vcpCandidates.map((s) => s.symbol),
    confirmed: patWhere((s) => s.status === "confirmed"),
    weak: patWhere((s) => s.status === "weak_breakout"),
    similar: patWhere((s) => s.status === "similar_not_uptrend"),
    patInvalidated: patWhere((s) => s.status === "invalidated"),
    patExtended: patWhere((s) => s.status === "extended"),
    noSetup: patWhere((s) => s.status === "no_setup"),
    patInsufficient: patWhere((s) => s.status === "insufficient_data"),
    candleStocks: stockCount(candle.map((s) => s.symbol)),
    candleSignals: unitCount("訊號", candle.map((s) => s.id)),
    bullCandleStocks: stockCount(
      candle.filter((s) => s.bias === "bullish").map((s) => s.symbol),
    ),
    bearCandleStocks: stockCount(
      candle.filter((s) => s.bias === "bearish").map((s) => s.symbol),
    ),
    chartCandidate: chartWhere((s) => s.status === "candidate"),
    chartConfirmedInclExtended: chartWhere(
      (s) => s.status === "confirmed" || s.status === "extended",
    ),
    chartConfirmedFresh: chartWhere((s) => s.status === "confirmed"),
    chartExtended: chartWhere((s) => s.status === "extended"),
    patternCandidateStocks: stockCount([
      ...pat.filter(active).map((s) => s.symbol),
      ...chartPrimary
        .filter((s) => s.status === "candidate")
        .map((s) => s.symbol),
    ]),
    v4StocksWithBestActive: stockCount(
      v4
        .filter(
          (s) =>
            PS_ACTIVE_STATUSES.includes(s.status as PsStatus) &&
            s.rr !== null,
        )
        .map((s) => s.symbol),
    ),
    v4Quarantined: unitCount(
      "訊號",
      v4.filter((s) => s.disposition === "quarantined").map((s) => s.id),
    ),
  };
}

// ---- VCP reconciliation (every VCP number, one derivation) ----------

export interface VcpReconciliation {
  /** Tile/summary/changes headline: pat active VCP stocks. */
  active: UnitCount;
  candidate: UnitCount;
  weak: UnitCount;
  confirmed: UnitCount;
  similar: UnitCount;
  invalidated: UnitCount;
  /** All pat VCP stocks (active+similar+invalidated+extended). */
  allPat: UnitCount;
  /** Grid contract count: v4 daily VCP signals, quality >=0. */
  gridDailyContract: UnitCount;
  /** Grid display default: v4 daily VCP signals, quality >=60. */
  gridDailyDisplay: UnitCount;
  /** v4 daily VCP whose trend gate failed (similar_not_uptrend):
   *  in grid status5 they read forming/just_breakout/extended. */
  gridTrendGateFail: UnitCount;
}

/** Every VCP number on every surface, derived once. Tile, summary,
 *  screener pat_type/pat_state, changes curr and grid VCP tile must
 *  all be readable off this object; parity tests lock the identities
 *  active=candidate+weak+confirmed and allPat=active+similar+
 *  invalidated(+extended). Grid numbers are v4 shadow signals under
 *  an explicit quality threshold — never the tile number. */
export function reconcileVcp(signals: ProjectedSignal[]): VcpReconciliation {
  const pat = signals.filter((s) => s.source === "pat" && s.family === "VCP");
  const stocks = (pred: (s: ProjectedSignal) => boolean) =>
    stockCount(pat.filter(pred).map((s) => s.symbol));
  const grid = signals.filter(
    (s) => s.source === "pattern_scan_v4" && s.pattern === "VCP" &&
      s.timeframe === "daily",
  );
  const gridCount = (pred: (s: ProjectedSignal) => boolean) =>
    unitCount("訊號", grid.filter(pred).map((s) => s.id));
  return {
    active: stocks((s) => isActivePatState(s.status)),
    candidate: stocks((s) => s.status === "candidate"),
    weak: stocks((s) => s.status === "weak_breakout"),
    confirmed: stocks((s) => s.status === "confirmed"),
    similar: stocks((s) => s.status === "similar_not_uptrend"),
    invalidated: stocks((s) => s.status === "invalidated"),
    allPat: stockCount(pat.map((s) => s.symbol)),
    gridDailyContract: gridCount(() => true),
    gridDailyDisplay: gridCount((s) => (s.quality ?? 0) >= 60),
    gridTrendGateFail: gridCount(
      (s) => s.trendGate === "similar_not_uptrend" ||
        s.legacyState === "similar_not_uptrend",
    ),
  };
}

// ---- Pattern Scan v4 grid + drilldown -------------------------------

export interface PatternCatalogEntry {
  pattern: string;
  nameZh: string;
  direction: string;
}

export interface PatternGridQuery {
  timeframe: string;
  status: PsStatus | "all";
  minQuality: number;
  pattern: string | null;
}

export interface PatternGridTile extends PatternCatalogEntry {
  /** Tile count: signal instances （訊號）, detectors overlap. */
  signals: UnitCount;
  /** Distinct stocks behind those signals （檔）. */
  stocks: UnitCount;
}

export interface PatternGrid {
  tiles: PatternGridTile[];
  /** All signals under the query （訊號）; equals the tile sum. */
  totalSignals: UnitCount;
  /** Distinct stocks under the query （檔）. */
  totalStocks: UnitCount;
  /** Quarantined (expired) signals under timeframe/quality, before
   *  the status filter （訊號） — labelled, never active-counted. */
  quarantined: UnitCount;
  /** Drilldown for the selected tile: signal ids are exactly the
   *  tile's ids (parity by construction), symbols the 檔 behind. */
  drilldown: { signals: UnitCount; stocks: UnitCount } | null;
}

/** Grid counts from the same signal list as everything else. The
 *  catalog (65 detectors incl. zero-hit tiles) supplies tile
 *  identity/labels only; every count comes from `signals`. 1H/4H
 *  have no signals in the list, so they honestly project to zero. */
export function projectPatternGrid(
  signals: ProjectedSignal[],
  catalog: PatternCatalogEntry[],
  q: PatternGridQuery,
): PatternGrid {
  // Threshold is explicit: minQuality 0 is the contract count; the
  // grid's ≥60 display default is a labelled filter on top. Unknown
  // quality fails a positive threshold, never coerced.
  const inScope = signals.filter(
    (s) =>
      s.source === "pattern_scan_v4" &&
      s.timeframe === q.timeframe &&
      (s.quality ?? 0) >= q.minQuality,
  );
  const filtered =
    q.status === "all"
      ? inScope
      : inScope.filter((s) => s.status === q.status);
  const byPattern = new Map<string, ProjectedSignal[]>();
  for (const s of filtered) {
    const list = byPattern.get(s.pattern as string) ?? [];
    list.push(s);
    byPattern.set(s.pattern as string, list);
  }
  const tiles = catalog.map((c) => {
    const list = byPattern.get(c.pattern) ?? [];
    return {
      ...c,
      signals: unitCount("訊號", list.map((s) => s.id)),
      stocks: stockCount(list.map((s) => s.symbol)),
    };
  });
  const drill = q.pattern
    ? (byPattern.get(q.pattern) ?? [])
    : null;
  return {
    tiles,
    totalSignals: unitCount("訊號", filtered.map((s) => s.id)),
    totalStocks: stockCount(filtered.map((s) => s.symbol)),
    quarantined: unitCount(
      "訊號",
      inScope
        .filter((s) => s.disposition === "quarantined")
        .map((s) => s.id),
    ),
    drilldown: drill
      ? {
          signals: unitCount("訊號", drill.map((s) => s.id)),
          stocks: stockCount(drill.map((s) => s.symbol)),
        }
      : null,
  };
}

// ---- 自上次掃描變化 (changes) ----------------------------------------

export interface ChangesInput {
  summary: {
    patActivePrev: number;
    patActiveCurr: number;
    chartPrimaryCandidatePrev: number;
    chartPrimaryCandidateCurr: number;
    chartPrimaryConfirmedPrev: number;
    chartPrimaryConfirmedCurr: number;
  };
  patActiveEntered: string[];
  patActiveLeft: string[];
  patTransitions: {
    symbol: string;
    from: (string | null)[];
    to: (string | null)[];
  }[];
  chartTransitions: { symbol: string }[];
  canSlimTransitions: Record<string, { symbol: string }[]>;
}

export interface ChangesTile {
  label: string;
  /** Previous-scan count: embedded summary (prev rows are not in the
   *  client payload, so this side cannot be re-derived here). */
  prev: number;
  /** Current count: derived from the signal list, with its ids. */
  curr: UnitCount;
}

export interface ChangesProjection {
  patActive: ChangesTile;
  chartCandidate: ChangesTile;
  chartConfirmed: ChangesTile;
  patActiveEntered: UnitCount;
  patActiveLeft: UnitCount;
  /** Transition counts: pat/chart are per-stock （檔）; CAN SLIM is
   *  per (stock, letter) pair （項）, not stocks. */
  patTransitions: UnitCount;
  chartTransitions: UnitCount;
  canSlimTransitions: UnitCount;
}

/** Changes counts: current side from the one signal list (parity
 *  with the embedded summary curr values is test-asserted), entered/
 *  left and transition counts from their id lists. */
export function projectChanges(
  changes: ChangesInput,
  signals: ProjectedSignal[],
): ChangesProjection {
  const summary = summarizePatterns(signals);
  return {
    patActive: {
      label: "VCP／杯柄活躍",
      prev: changes.summary.patActivePrev,
      curr: summary.patternActive,
    },
    chartCandidate: {
      label: "圖表主形態候選",
      prev: changes.summary.chartPrimaryCandidatePrev,
      curr: summary.chartCandidate,
    },
    chartConfirmed: {
      label: "圖表主形態確認（含已延伸）",
      prev: changes.summary.chartPrimaryConfirmedPrev,
      curr: summary.chartConfirmedInclExtended,
    },
    patActiveEntered: stockCount(changes.patActiveEntered),
    patActiveLeft: stockCount(changes.patActiveLeft),
    patTransitions: stockCount(changes.patTransitions.map((x) => x.symbol)),
    chartTransitions: stockCount(
      changes.chartTransitions.map((x) => x.symbol),
    ),
    canSlimTransitions: unitCount(
      "項",
      Object.entries(changes.canSlimTransitions).flatMap(([letter, xs]) =>
        xs.map((x) => `${x.symbol}:${letter}`),
      ),
    ),
  };
}
