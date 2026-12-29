import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, type ApiResponse } from "./api";
import {
ScreenerPanel, COND_BY_ID, COND_STATE4_ZH, OVERVIEW_SHORTCUTS, SECTOR_ZH,
evalConds, fourStateCounts, injectConds, overviewShortcutCount,
runtimeAbsentOptions,
sortedCondEntries, whyMatched, type ApplyRecord, type CondState,
type CondState4, type OverviewShortcut,
} from "./screener";
import { InfoButton, Modal } from "./dialog";
import { csvRow } from "./csv";
import { PatternScanCard, PatternRrSection, rrSummaryText } from "./pattern-scan";
// All pattern counts (overview tiles, 形態偵測 summary, v4 grid,
// changes current side) derive from the one projected signal list;
// canonical pattern statuses live only in pattern-projection.ts.
import {
  canonicalChartStatus, canonicalPatState, countByCanonicalPatState,
  formatCount, isActivePatState, patFamily, patStateZh,
  projectChanges, projectPatternSignals, reconcileVcp, summarizePatterns,
  type ProjectedSignal,
} from "./pattern-projection";

type Scan = ApiResponse<typeof api, "getScan">;
type Stock = Scan["results"][number];
// Last manual refresh (CNN + indices + Yahoo whole-market movers),
// persisted server-side; null = never.
type Live = ApiResponse<typeof api, "getLive">["live"];
type LiveMovers = NonNullable<Live>["movers"];
type Volatility = ApiResponse<typeof api, "getLive">["volatility"];
/** I v1 pass/fail/unknown counts (ledger from meta, pool derived). */
type ICounts = { pass: number; fail: number; unknown: number };

function fmtVolume(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return `${Math.round(v)}`;
}

function fmtRefreshedAt(iso: string): string {
  return new Date(iso).toLocaleString("zh-HK", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}
type MoverListKey = "gainers" | "losers" | "volume";
/** Per-list success time: a partial refresh must not lend a fresh
 *  timestamp to a retained list. Legacy stored payloads without
 *  fetchedAtByList fall back to the single fetchedAt for lists they
 *  actually carry; an empty never-fetched list stays null. */
function moverListFetchedAt(
  movers: LiveMovers,
  key: MoverListKey,
): string | null {
  if (!movers) return null;
  return (
    movers.fetchedAtByList?.[key] ??
    (movers[key].length > 0 ? movers.fetchedAt : null)
  );
}
function moverListNote(movers: LiveMovers, key: MoverListKey): string | null {
  if (!movers) return null;
  const at = moverListFetchedAt(movers, key);
  return at
    ? `即時全市場 Yahoo · 呢個榜刷新 ${fmtRefreshedAt(at)}`
    : "呢個全市場榜尚未成功刷新（無舊值），撳頂部刷新掣再試";
}
function moverTimesSummary(movers: LiveMovers): string {
  if (!movers) return "";
  const part = (key: MoverListKey, label: string) => {
    const at = moverListFetchedAt(movers, key);
    return `${label} ${at ? fmtRefreshedAt(at) : "未刷新"}`;
  };
  return `${part("gainers", "升幅")} · ${part("losers", "跌幅")} · ${part("volume", "成交量")}`;
}
type RuleStatus = "pass" | "fail" | "unknown" | "not_applicable";
type Tab = "overview" | "movers" | "screen" | "watch";
// Top 10 categories in 異動監測： mover lists + the rankings moved
// from 總覽 (RS / nearest pivot / volume ratio / sector median RS).
// 成交量 (volume: Yahoo most_actives, absolute shares, whole market) and
// 量比異動 (volumeSurge: volume ÷ prior-50d average, index-pool snapshot)
// are different measures, kept as separate categories.
type MoverCategory =
  | "gainers"
  | "losers"
  | "volume"
  | "volumeSurge"
  | "gapUp"
  | "gapDown"
  | "nearPivot"
  | "rs"
  | "nearestPivot"
  | "volumeRatio"
  | "sectorRs";

// Search + sort only: every actual filter condition lives in the
// custom-condition state (conds); overview tiles inject conditions
// from OVERVIEW_SHORTCUTS in screener.tsx.
interface FilterState {
  search: string;
  sort: string;
}

const DEFAULT_FILTER: FilterState = {
  search: "",
  sort: "rs-desc",
};

const INDEX_ZH: Record<string, string> = {
  SPX: "標普500",
  NDX: "納指100",
  DJI: "道指30",
};

function IndexBadges({
  indices,
  full = false,
}: {
  indices: Stock["indices"];
  full?: boolean;
}) {
  return (
    <span className="inline-flex flex-wrap items-center gap-1 align-middle">
      {indices.map((idx) => (
        <span
          key={idx}
          title={`${INDEX_ZH[idx] ?? idx}成分股`}
          className={
            full
              ? "rounded-full border border-[var(--border)] bg-[var(--surface-low)] px-2 py-0.5 text-[11.5px] font-bold text-[var(--dim)]"
              : "rounded-full border border-[var(--border)] bg-[var(--surface-low)] px-1.5 py-px text-[10px] font-extrabold tracking-wide text-[var(--dim)]"
          }
        >
          {full ? `${idx} ${INDEX_ZH[idx] ?? ""}` : idx}
        </span>
      ))}
    </span>
  );
}

const MINERVINI_LABELS: [string, string][] = [
  ["price_above_150_200", "現價高於 150 日及 200 日均線"],
  ["ma150_above_200", "150 日均線高於 200 日均線"],
  ["ma200_rising", "200 日均線呈升勢（對比 20 個交易日前）"],
  ["ma50_above_150_200", "50 日均線高於 150 日及 200 日均線"],
  ["price_above_50", "現價高於 50 日均線"],
  ["above_52w_low", "現價高於 52 週低點至少 30%"],
  ["near_52w_high", "現價位於 52 週高點 25% 以內"],
  ["relative_strength", "Muse RS 評級 ≥ 70"],
];

const CANSLIM_LABELS: [string, string][] = [
  ["C", "最新季 EPS 同比增長 ≥ 25%"],
  ["A", "年度 EPS 三年 CAGR ≥ 25% 且逐年上升"],
  ["N", "新高或已核實催化事件"],
  ["S", "突破 50 日收市新高代理樞紐且量比 ≥ 1.4"],
  ["L", "Muse RS 評級 ≥ 80（領先者）"],
  ["I", "機構支持"],
  ["M", "市場方向（本地代理，非 IBD 市場確認）"],
];

const REASON_ZH: Record<string, string> = {
  catalyst_source_unverified: "催化事件來源未驗證，且未創 252 日新高，N 待補證據",
  phase1_no_institutional_source: "I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）：I v1 結果見下方機構持股區塊，Yahoo holders 只作 fallback，Form 4 係內部人代理",
  i_v1_not_promoted_shadow: "I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）：I v1 結果見下方機構持股區塊，Yahoo holders 只作 fallback，Form 4 係內部人代理",
  no_breakout: "未突破 50 日收市新高代理樞紐",
  not_first_breakout: "已在樞紐之上，非首次突破日",
  prior_eps_nonpositive_incomparable: "去年同期 EPS ≤ 0，增長率不可比",
  no_single_quarter_eps_disclosed: "無明確披露的單季 EPS（不以全年減前三季推導）",
  no_prior_year_same_quarter: "缺去年同季 EPS",
  fewer_than_4_annual_eps: "已發布財年 EPS 不足四年",
  annual_periods_not_consecutive: "年度 EPS 期間不連續",
  rs_not_published_or_unranked: "未獲 Muse RS 排名（歷史不足）",
  insufficient_history: "上市歷史不足 253 個收市價，未納入 RS 排名",
  no_pivot_data: "無形態樞紐數據，此模式待補",
  no_confirmed_event: "無已確認突破事件（確認後 5 個交易日內才算）",
  pattern_state_candidate: "形態仍為候選，未突破樞紐",
  pattern_state_invalidated: "形態已失效",
  pattern_state_expired: "形態已過期",
  trend_gate_not_met: "結構相似但未處上升趨勢，前置條件未符合",
  insufficient_data: "資料不足，未判定",
};

// I v1 ENFORCED (i.public_13f_broadening.v1) display labels. The
// outcome IS the official CAN SLIM I (server overrides rules.I);
// unknown stays grey "?", never coerced. Enforced 2026-12-22 by
// operator decision; promotion gate unmet (1/2, 0/2), not a gate pass.
const I_SHADOW_ZH: Record<string, string> = {
  pass: "通過",
  fail: "未通過",
  unknown: "未知",
  not_applicable: "不適用",
};
const I_SHADOW_REASON_ZH: Record<string, string> = {
  broadening_below_threshold: "廣度增減未達門檻",
  below_min_managers: "今季 manager 數低於 20",
  possible_corporate_action_artifact: "CUSIP／改名 artifact，證據未解，維持未知",
  no_cusip_figi_mapping: "無 CUSIP/FIGI 對照，維持未知",
  cohort_resolution_below_95pct: "cohort 解析低於 95%，維持未知",
  out_of_scope: "明確不在適用範圍",
};

const SORT_OPTIONS: [string, string][] = [
  ["rs-desc", "Muse RS 高至低"],
  ["rs-asc", "Muse RS 低至高"],
  ["pivot-near", "距 50 日樞紐最近優先"],
  ["passed-desc", "通過項數多至少"],
  ["change20-desc", "20 日升幅高至低"],
  ["close-desc", "收市價高至低"],
  ["symbol", "代號 A–Z"],
];

function pivotOf(s: Stock): number | null {
  return s.canSlim.evidence.S?.pivot ?? null;
}
function pivotDist(s: Stock): number | null {
  const p = pivotOf(s);
  return p && p > 0 ? s.close / p - 1 : null;
}
function change20(s: Stock): number | null {
  const a = s.spark20[0];
  const b = s.spark20[s.spark20.length - 1];
  return a && b && a > 0 ? b / a - 1 : null;
}
function isPatternActive(s: Stock): boolean {
  return isActivePatState(s.pat.state);
}
function patternName(s: Stock): string {
  const fam = patFamily(s.pat.pattern);
  if (fam === "VCP") return "VCP";
  if (fam === "CUP") return "杯柄";
  return s.pat.pattern ?? "";
}
function patternBadge(s: Stock): { label: string; cls: string } | null {
  const name = patternName(s);
  switch (canonicalPatState(s.pat.state)) {
    case "candidate":
      return { label: `${name} 候選`, cls: "bg-[var(--accent)] text-white" };
    case "confirmed":
      return { label: `${name} 確認突破`, cls: "bg-[var(--green)] text-white" };
    case "weak_breakout":
      return { label: `${name} 弱量突破`, cls: "bg-[#b7791f] text-white" };
    case "extended":
      return { label: `${name} 已延伸`, cls: "bg-[var(--grey-bg)] text-[var(--dim)]" };
    case "similar_not_uptrend":
      return { label: `${name} 結構相似・未處上升趨勢`, cls: "bg-[var(--accent-soft)] text-[var(--accent)]" };
    case "invalidated":
      return { label: `${name} 已失效`, cls: "bg-[var(--red-bg)] text-[var(--red)]" };
    case "expired":
      return { label: `${name} 已過期`, cls: "bg-[var(--grey-bg)] text-[var(--dim)]" };
    default:
      return null;
  }
}
function patternStateZh(s: Stock): string {
  const b = patternBadge(s);
  if (b) return b.label;
  if (canonicalPatState(s.pat.state) === "insufficient_data")
    return "資料不足，未判定形態";
  return "無形態（no_setup）";
}
type CandleSignal = Stock["candle"]["signals"][number];
type ChartPattern = NonNullable<Stock["chartPat"]["primary"]>;

const DIRECTION_ZH: Record<string, string> = {
  bullish: "看漲",
  bearish: "看跌",
  neutral: "中性",
};
const TREND_ZH: Record<string, string> = {
  up: "上升",
  down: "下降",
  sideways: "橫行",
  flat: "持平",
};

function strongestCandle(s: Stock): CandleSignal | null {
  const sorted = [...s.candle.signals].sort(
    (a, b) => b.strength - a.strength || a.barsAgo - b.barsAgo,
  );
  return sorted[0] ?? null;
}
function candleBadge(s: Stock): { label: string; cls: string } | null {
  const sig = strongestCandle(s);
  if (!sig || (sig.strength < 2 && sig.barsAgo !== 0)) return null;
  const cls =
    sig.direction === "bullish"
      ? "bg-[var(--green-bg)] text-[var(--green)]"
      : sig.direction === "bearish"
        ? "bg-[var(--red-bg)] text-[var(--red)]"
        : "bg-[var(--grey-bg)] text-[var(--dim)]";
  const when = sig.barsAgo === 0 ? "今日" : `${sig.barsAgo}日前`;
  return {
    label: `蠟燭 ${sig.nameZh} ${"★".repeat(sig.strength)} · ${when}${sig.needsConfirm ? " · 待確認" : ""}`,
    cls,
  };
}
function chartBadge(s: Stock): { label: string; cls: string } | null {
  const p = s.chartPat.primary;
  const status = p ? canonicalChartStatus(p.status, p.extended) : null;
  if (!p || (status !== "candidate" && status !== "confirmed" && status !== "extended"))
    return null;
  // 已延伸 (canonical "extended") is greyed out like the VCP extended
  // badge, so a fresh confirmation stands out from a stale one.
  const cls = status === "extended"
    ? "bg-[var(--grey-bg)] text-[var(--dim)]"
    : status === "confirmed"
      ? p.direction === "bullish"
        ? "bg-[var(--green)] text-white"
        : p.direction === "bearish"
          ? "bg-[var(--red)] text-white"
          : "bg-[var(--accent)] text-white"
      : p.direction === "bullish"
        ? "bg-[var(--green-bg)] text-[var(--green)]"
        : p.direction === "bearish"
          ? "bg-[var(--red-bg)] text-[var(--red)]"
          : "bg-[var(--accent-soft)] text-[var(--accent)]";
  return { label: `${p.nameZh} ${p.statusLabel}`, cls };
}
function passedTotal(s: Stock): number {
  return (
    s.minervini.passed +
    Object.values(s.canSlim.rules).filter((v) => v === "pass").length
  );
}
function fmt(n: number | null | undefined, digits = 2): string {
  return n === null || n === undefined || !Number.isFinite(n)
    ? "—"
    : n.toLocaleString("en-US", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
}
function pct(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—";
  return `${n >= 0 ? "+" : ""}${(n * 100).toFixed(digits)}%`;
}

function applyFilter(rows: Stock[], f: FilterState): Stock[] {
  const q = f.search.trim().toLowerCase();
  const out = q
    ? rows.filter((s) => {
        const hay =
          `${s.symbol} ${s.name} ${s.sector} ${SECTOR_ZH[s.sector] ?? ""} ${s.indices.join(" ")} ${s.indices.map((i) => INDEX_ZH[i] ?? "").join(" ")}`.toLowerCase();
        return hay.includes(q);
      })
    : rows;
  const rsVal = (s: Stock) => s.rs?.rating ?? -1;
  const sorted = [...out];
  switch (f.sort) {
    case "rs-asc":
      sorted.sort((a, b) => rsVal(a) - rsVal(b) || a.symbol.localeCompare(b.symbol));
      break;
    case "pivot-near":
      sorted.sort(
        (a, b) =>
          Math.abs(pivotDist(a) ?? 9) - Math.abs(pivotDist(b) ?? 9) ||
          rsVal(b) - rsVal(a) || a.symbol.localeCompare(b.symbol),
      );
      break;
    case "passed-desc":
      sorted.sort((a, b) => passedTotal(b) - passedTotal(a) || rsVal(b) - rsVal(a) || a.symbol.localeCompare(b.symbol));
      break;
    case "change20-desc":
      sorted.sort((a, b) => (change20(b) ?? -9) - (change20(a) ?? -9) || a.symbol.localeCompare(b.symbol));
      break;
    case "close-desc":
      sorted.sort((a, b) => b.close - a.close || a.symbol.localeCompare(b.symbol));
      break;
    case "day-desc":
      sorted.sort((a, b) => (b.dayChangePct ?? -99) - (a.dayChangePct ?? -99) || rsVal(b) - rsVal(a) || a.symbol.localeCompare(b.symbol));
      break;
    case "volratio-desc":
      sorted.sort((a, b) => (b.volumeRatio50 ?? -1) - (a.volumeRatio50 ?? -1) || rsVal(b) - rsVal(a) || a.symbol.localeCompare(b.symbol));
      break;
    case "symbol":
      sorted.sort((a, b) => a.symbol.localeCompare(b.symbol));
      break;
    default:
      sorted.sort((a, b) => rsVal(b) - rsVal(a) || a.symbol.localeCompare(b.symbol));
  }
  return sorted;
}

function download(filename: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Sparkline({
  data,
  width = 96,
  height = 32,
  large = false,
}: {
  data: number[];
  width?: number;
  height?: number;
  large?: boolean;
}) {
  const pts = data.filter((v) => Number.isFinite(v) && v > 0);
  if (pts.length < 2) {
    return (
      <span className="text-xs text-[var(--faint)]" aria-label="無 sparkline 資料">
        無 20 日走勢
      </span>
    );
  }
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const span = max - min || 1;
  const pad = large ? 6 : 3;
  const coords = pts.map((v, i) => {
    const x = pad + (i / (pts.length - 1)) * (width - pad * 2);
    const y = pad + (1 - (v - min) / span) * (height - pad * 2);
    return [x, y] as const;
  });
  const line = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const first = pts[0] ?? 0;
  const last = pts[pts.length - 1] ?? 0;
  const up = last >= first;
  const color = up ? "var(--green)" : "var(--red)";
  const lastPt = coords[coords.length - 1];
  return (
    <span className="inline-flex flex-col gap-0.5">
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`走勢，${up ? "上升" : "下跌"} ${pct(first ? last / first - 1 : null)}`}
        className="shrink-0"
      >
        <polygon
          points={`${pad},${height - pad} ${line} ${width - pad},${height - pad}`}
          fill={up ? "rgba(0,106,99,.12)" : "rgba(186,26,26,.12)"}
        />
        <polyline
          points={line}
          fill="none"
          stroke={color}
          strokeWidth={large ? 2.2 : 1.6}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {lastPt && <circle cx={lastPt[0]} cy={lastPt[1]} r={large ? 3 : 2.2} fill={color} />}
      </svg>
      {large && (
        <span className="flex justify-between text-[11px] tabular-nums text-[var(--faint)]" style={{ width }}>
          <span>低 {fmt(min)}</span>
          <span>高 {fmt(max)}</span>
        </span>
      )}
    </span>
  );
}

type WeeklyBar = [string, number, number, number, number, number];

/**
 * Full-width 2-year weekly candlestick chart for screener preview rows:
 * weekly OHLC candles, 10-week (blue) and 30-week (orange) moving
 * averages of weekly closes, and weekly volume bars along the bottom.
 * The last bar is the current week to date (snapshot Monday), drawn
 * lighter; short-history names simply have fewer bars / no 30-week line.
 */
function WeeklyChart({ symbol, bars }: { symbol: string; bars: WeeklyBar[] }) {
  const W = 360;
  const H = 190;
  const padL = 4;
  const padR = 44;
  const priceTop = 8;
  const priceBottom = 126;
  const volTop = 134;
  const volBottom = 166;
  const plotW = W - padL - padR;
  const n = bars.length;
  const closes = bars.map((b) => b[4]);
  const ma = (period: number): (number | null)[] => {
    const out: (number | null)[] = [];
    let sum = 0;
    closes.forEach((c, i) => {
      sum += c;
      if (i >= period) sum -= closes[i - period] ?? 0;
      out.push(i >= period - 1 ? sum / period : null);
    });
    return out;
  };
  const ma10 = ma(10);
  const ma30 = ma(30);
  let min = Infinity;
  let max = -Infinity;
  let maxVol = 0;
  bars.forEach((b) => {
    min = Math.min(min, b[3]);
    max = Math.max(max, b[2]);
    maxVol = Math.max(maxVol, b[5]);
  });
  [...ma10, ...ma30].forEach((v) => {
    if (v !== null) {
      min = Math.min(min, v);
      max = Math.max(max, v);
    }
  });
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) {
    max = min + 1;
  }
  const padPrice = (max - min) * 0.04;
  min -= padPrice;
  max += padPrice;
  const x = (i: number) => padL + ((i + 0.5) / Math.max(n, 1)) * plotW;
  const y = (v: number) =>
    priceTop + (1 - (v - min) / (max - min)) * (priceBottom - priceTop);
  const step = plotW / Math.max(n, 1);
  const bodyW = Math.max(1, Math.min(5, step * 0.68));
  const maPoints = (series: (number | null)[]) =>
    series
      .map((v, i) => (v === null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .filter((p): p is string => p !== null)
      .join(" ");
  const last = bars[n - 1];
  const lastMa10 = ma10[n - 1] ?? null;
  const lastMa30 = ma30[n - 1] ?? null;
  const gridVals = [0, 0.5, 1].map((f) => min + f * (max - min));
  const tickIdx = [0, 0.25, 0.5, 0.75, 1].map((f) =>
    Math.min(n - 1, Math.max(0, Math.round(f * (n - 1)))),
  );
  const priceLabel = (v: number) =>
    v >= 1000 ? fmt(v, 0) : v >= 100 ? fmt(v, 0) : fmt(v, v >= 10 ? 1 : 2);
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="block h-auto w-full"
      role="img"
      aria-label={`${symbol} 兩年週線圖，共 ${n} 週，最新收市 ${last ? fmt(last[4]) : "—"}，10 週均線 ${lastMa10 !== null ? fmt(lastMa10) : "歷史不足"}，30 週均線 ${lastMa30 !== null ? fmt(lastMa30) : "歷史不足"}，底部為每週成交量，最後一柱為本週至今`}
    >
      {gridVals.map((v, i) => (
        <g key={i}>
          <line x1={padL} x2={padL + plotW} y1={y(v)} y2={y(v)} stroke="var(--border)" strokeWidth={0.7} />
          <text x={padL + plotW + 4} y={y(v) + 3.5} fontSize={10} fill="var(--faint)" className="tabular-nums">
            {priceLabel(v)}
          </text>
        </g>
      ))}
      <line x1={padL} x2={padL + plotW} y1={volBottom} y2={volBottom} stroke="var(--border)" strokeWidth={0.7} />
      {bars.map((b, i) => {
        const up = b[4] >= b[1];
        const color = up ? "#0a7d6b" : "#c0392b";
        const partial = i === n - 1;
        const volH = maxVol > 0 ? (b[5] / maxVol) * (volBottom - volTop) : 0;
        return (
          <g key={b[0]} opacity={partial ? 0.55 : 1}>
            <rect
              x={x(i) - bodyW / 2}
              y={volBottom - volH}
              width={bodyW}
              height={Math.max(volH, 0.6)}
              fill={color}
              opacity={0.5}
            />
            <line x1={x(i)} x2={x(i)} y1={y(b[2])} y2={y(b[3])} stroke={color} strokeWidth={0.8} />
            <rect
              x={x(i) - bodyW / 2}
              y={y(Math.max(b[1], b[4]))}
              width={bodyW}
              height={Math.max(1, Math.abs(y(b[1]) - y(b[4])))}
              fill={color}
            />
          </g>
        );
      })}
      {ma10.some((v) => v !== null) && (
        <polyline points={maPoints(ma10)} fill="none" stroke="#2456a6" strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round" />
      )}
      {ma30.some((v) => v !== null) && (
        <polyline points={maPoints(ma30)} fill="none" stroke="#d97706" strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round" />
      )}
      {last && (
        <g>
          <rect x={padL + plotW + 2} y={y(last[4]) - 8} width={40} height={16} rx={3} fill="#f5c542" />
          <text x={padL + plotW + 22} y={y(last[4]) + 3.5} fontSize={10} fontWeight={700} textAnchor="middle" fill="#1c1c1a" className="tabular-nums">
            {priceLabel(last[4])}
          </text>
        </g>
      )}
      {n < 30 && (
        <text x={padL + 2} y={priceTop + 10} fontSize={10.5} fontWeight={700} fill="var(--dim)">
          歷史僅 {n} 週{n < 10 ? "，未有均線" : "，未有 30 週均線"}
        </text>
      )}
      {tickIdx.map((idx, i) => {
        const d = bars[idx]?.[0] ?? "";
        return (
          <text
            key={`${idx}-${i}`}
            x={x(idx)}
            y={H - 4}
            fontSize={10}
            textAnchor={i === 0 ? "start" : i === tickIdx.length - 1 ? "end" : "middle"}
            fill="var(--faint)"
            className="tabular-nums"
          >
            {d ? `${d.slice(2, 4)}/${d.slice(5, 7)}` : ""}
          </text>
        );
      })}
    </svg>
  );
}

function StatusChip({ label, status, display }: { label: string; status: RuleStatus; display?: string }) {
  const symbol = status === "pass" ? "✓" : status === "fail" ? "✕"
    : status === "not_applicable" ? "—" : "?";
  const word = status === "pass" ? "通過" : status === "fail" ? "不符合"
    : status === "not_applicable" ? "不適用" : "待補";
  const cls =
    status === "pass"
      ? "bg-[var(--green-bg)] text-[var(--green)]"
      : status === "fail"
        ? "bg-[var(--red-bg)] text-[var(--red)]"
        : "bg-[var(--grey-bg)] text-[var(--dim)]";
  return (
    <span
      className={`inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[11px] font-semibold ${cls}`}
      aria-label={`${label} ${word}`}
      title={`${label}：${word}`}
    >
      {display ?? label} {symbol}
    </span>
  );
}

function signedPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

export function App() {
  const queryClient = useQueryClient();
  const scan = useQuery({ queryKey: ["scan"], queryFn: () => api.getScan({}) });
  const watch = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => api.listWatchlist({}),
  });
  const compare = useQuery({
    queryKey: ["finviz-compare"],
    queryFn: () => api.listFinvizCompare({}),
  });
  const liveQ = useQuery({
    queryKey: ["live"],
    queryFn: () => api.getLive({}),
  });
  const live: Live = liveQ.data?.live ?? null;
  const volatility: Volatility | null = liveQ.data?.volatility ?? null;
  const refreshLive = useMutation({
    mutationFn: () => api.refreshLive({}),
    onSuccess: (data) => {
      queryClient.setQueryData(["live"], data);
      setNotice(
        data.errors.length > 0
          ? `刷新未完全成功：${data.errors.join("；")}`
          : "",
      );
    },
    onError: (e) =>
      setNotice(
        `刷新失敗，已保留舊值：${e instanceof Error ? e.message : String(e)}`,
      ),
  });
  const compareStatuses = compare.data?.statuses ?? {};
  const setCompare = useMutation({
    mutationFn: (args: {
      symbol: string;
      status: "unchecked" | "match" | "mismatch";
    }) => api.setFinvizCompare(args),
    onSuccess: (data) => {
      queryClient.setQueryData(["finviz-compare"], data);
      setNotice("");
    },
    onError: (e) => setNotice(`Finviz 比對狀態儲存失敗：${String(e)}`),
  });
  const [tab, setTab] = useState<Tab>("overview");
  const [moverCategory, setMoverCategory] = useState<MoverCategory>("gainers");
  function goMovers(category: MoverCategory) {
    setMoverCategory(category);
    setTab("movers");
  }
  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [tab]);
  const [applied, setApplied] = useState<FilterState>(DEFAULT_FILTER);
  // Neon model: custom conditions are the single source of truth; presets
  // (and legacy overview shortcuts) inject conditions into this state.
  const [conds, setConds] = useState<CondState>({});
  // Recent Changes (newest first): preset applies and overview/sector
  // shortcut injections all land here, preserving every revoke window.
  const [history, setHistory] = useState<ApplyRecord[]>([]);
  const [page, setPage] = useState(1);
  const [filterOpen, setFilterOpen] = useState(false);
  const [selected, setSelected] = useState<Stock | null>(null);
  const [whyStock, setWhyStock] = useState<Stock | null>(null);
  const [notice, setNotice] = useState("");

  const watchSymbols = watch.data?.symbols ?? [];
  const watchSet = useMemo(() => new Set(watchSymbols), [watchSymbols]);

  // Favourite star: optimistic toggle against the server-backed
  // watchlist, rolled back if the save fails.
  const toggleWatch = useMutation({
    mutationFn: (args: { symbol: string; watched: boolean }) =>
      api.setWatchlist(args),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["watchlist"] });
      const prev = queryClient.getQueryData<{
        symbols: string[];
        entries: { symbol: string; addedAt: string }[];
      }>(["watchlist"]);
      queryClient.setQueryData<{
        symbols: string[];
        entries: { symbol: string; addedAt: string }[];
      }>(["watchlist"], (old) => {
        const symbols = old?.symbols ?? [];
        const entries = old?.entries ?? [];
        return {
          symbols: args.watched
            ? symbols.includes(args.symbol) ? symbols : [...symbols, args.symbol]
            : symbols.filter((s) => s !== args.symbol),
          entries: args.watched
            ? entries.some((e) => e.symbol === args.symbol)
              ? entries
              : [...entries, { symbol: args.symbol, addedAt: new Date().toISOString() }]
            : entries.filter((e) => e.symbol !== args.symbol),
        };
      });
      return { prev };
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["watchlist"], data);
      setNotice("");
    },
    onError: (e, _args, context) => {
      if (context?.prev) queryClient.setQueryData(["watchlist"], context.prev);
      setNotice(`觀察名單儲存失敗：${String(e)}`);
    },
  });

  const rows = useMemo(() => scan.data?.results ?? [], [scan.data]);
  const absent = useMemo(() => runtimeAbsentOptions(rows), [rows]);
  const filtered = useMemo(
    () => applyFilter(evalConds(rows, conds), {
      ...DEFAULT_FILTER, search: applied.search, sort: applied.sort,
    }),
    [rows, conds, applied.search, applied.sort],
  );
  const condCount = Object.keys(conds).length;
  const fourCounts = useMemo(
    () => (condCount > 0 ? fourStateCounts(rows, conds) : null),
    [rows, conds, condCount],
  );
  const pageCount = Math.max(1, Math.ceil(filtered.length / 25));
  const safePage = Math.min(page, pageCount);
  const pageRows = filtered.slice((safePage - 1) * 25, safePage * 25);
  // Weekly preview charts load lazily for the visible result page only.
  // Debounced: typing in search / paging quickly must not fire a fetch
  // per intermediate page; placeholderData keeps the previous page's
  // charts on screen instead of blanking every card to a spinner.
  const pageSymbols = pageRows.map((s) => s.symbol);
  const pageSymbolsKey = pageSymbols.join(",");
  const [debouncedSymbolsKey, setDebouncedSymbolsKey] = useState("");
  useEffect(() => {
    const id = setTimeout(() => setDebouncedSymbolsKey(pageSymbolsKey), 300);
    return () => clearTimeout(id);
  }, [pageSymbolsKey]);
  const weeklyQ = useQuery({
    queryKey: ["weekly-charts", debouncedSymbolsKey],
    queryFn: () =>
      api.getWeeklyCharts({
        symbols: debouncedSymbolsKey ? debouncedSymbolsKey.split(",") : [],
      }),
    enabled: tab === "screen" && debouncedSymbolsKey.length > 0,
    staleTime: Infinity,
    placeholderData: keepPreviousData,
  });
  const watchStocks = useMemo(
    () =>
      watchSymbols
        .map((sym) => rows.find((r) => r.symbol === sym))
        .filter((r): r is Stock => Boolean(r)),
    [watchSymbols, rows],
  );
  // Saved symbols no longer in the scan pool: surfaced in the watch
  // tab instead of silently vanishing from the count.
  const watchMissing = useMemo(
    () => watchSymbols.filter((sym) => !rows.some((r) => r.symbol === sym)),
    [watchSymbols, rows],
  );
  // Current-pool I v1 counts derived from the per-stock outcomes in
  // this payload (ledger counts come from meta.institutional.iShadow);
  // every label quoting them reads from here / meta, never literals.
  const iPool = useMemo(() => {
    const counts = { pass: 0, fail: 0, unknown: 0 };
    for (const r of rows) {
      const o = r.sec13f.iShadow.outcome;
      if (o === "pass" || o === "fail" || o === "unknown") counts[o] += 1;
    }
    return counts;
  }, [rows]);
  const sectors = useMemo(() => {
    const counts = new Map<string, number>();
    for (const r of rows) counts.set(r.sector, (counts.get(r.sector) ?? 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [rows]);
  // The one projected signal list: overview pattern tiles, the
  // 形態偵測 summary, the v4 grid and the changes current side all
  // derive from it (pattern-projection.ts, parity-tested against the
  // conditions the tiles inject).
  const patternSignals = useMemo(
    () => projectPatternSignals(rows),
    [rows],
  );
  const patternSummary = useMemo(
    () => summarizePatterns(patternSignals),
    [patternSignals],
  );
  const stats = useMemo(
    () => ({
      total: rows.length,
      // Non-pattern overview tiles: same condition table the tiles
      // inject (OVERVIEW_SHORTCUTS), evaluated standalone.
      minervini: overviewShortcutCount(rows, "minervini"),
      canSlim: overviewShortcutCount(rows, "canSlim"),
      near: overviewShortcutCount(rows, "nearPivot"),
      cross: overviewShortcutCount(rows, "cross"),
      // Pattern tiles/summary: projection counts （檔）, ids included.
      vcpCand: patternSummary.vcpCandidate.count,
      vcpActive: patternSummary.vcpActive.count,
      vcpCandidateSymbols: patternSummary.vcpCandidateSymbols,
      cupCand: patternSummary.cupCandidate.count,
      confirmed: patternSummary.confirmed.count,
      weak: patternSummary.weak.count,
      similar: patternSummary.similar.count,
      patternActive: patternSummary.patternActive.count,
      noSetup: patternSummary.noSetup.count,
      patInsufficient: patternSummary.patInsufficient.count,
      candleNames: patternSummary.candleStocks.count,
      candleSignals: patternSummary.candleSignals.count,
      patternCandidate: patternSummary.patternCandidateStocks.count,
      bullCandle: patternSummary.bullCandleStocks.count,
      bearCandle: patternSummary.bearCandleStocks.count,
      chartCandidate: patternSummary.chartCandidate.count,
      chartConfirmed: patternSummary.chartConfirmedInclExtended.count,
      indexCounts: {
        SPX: rows.filter((r) => r.indices.includes("SPX")).length,
        NDX: rows.filter((r) => r.indices.includes("NDX")).length,
        DJI: rows.filter((r) => r.indices.includes("DJI")).length,
      } as Record<string, number>,
    }),
    [rows, patternSummary],
  );

  // Overview shortcuts UNION-inject like presets: existing/manual
  // conditions are retained, conflicts are last-write-wins and land in
  // Recent Changes with a revoke window. They never replace the set.
  // The injected conditions are OVERVIEW_SHORTCUTS[kind] — the same
  // table the tile counts are computed from.
  function applyShortcut(kind: OverviewShortcut) {
    const shortcut = OVERVIEW_SHORTCUTS[kind];
    const { next: merged, record } = injectConds(
      conds, shortcut.conds,
      { id: "shortcut-overview", name: shortcut.name }, absent);
    setConds(merged);
    setHistory([record, ...history].slice(0, 10));
    setApplied({ search: applied.search, sort: applied.sort });
    setPage(1);
    setTab("screen");
  }
  function applySector(sector: string) {
    const { next: merged, record } = injectConds(
      conds, { sector: [sector] },
      { id: "shortcut-sector", name: `行業捷徑：${SECTOR_ZH[sector] ?? sector}` },
      absent);
    setConds(merged);
    setHistory([record, ...history].slice(0, 10));
    setApplied({ search: applied.search, sort: applied.sort });
    setPage(1);
    setTab("screen");
  }
  function exportCsv() {
    const head =
      "symbol,name,sector,indices,close,rs_rating,rs_percentile,pivot,pivot_dist_pct,change20_pct,volume_ratio_50,day_change_pct,gap_pct,range_pct,recent_8k,latest_8k_date,minervini_passed,pattern,pattern_state,pattern_pivot,pattern_dist_pct,atr14,candle_strongest,candle_bias,candle_strength,candle_bars_ago,candle_short_trend,candle_macro_trend,candle_needs_confirm,chart_pattern,chart_status,chart_neckline,chart_invalidation,chart_dist_pct,chart_target,sr_support_dist_pct,sr_resistance_dist_pct,sr_max_touches,tl_kinds,multiple_top_level,multiple_top_touches,multiple_bottom_level,multiple_bottom_touches,channel_direction,channel_slope_pct_per20,can_slim_C,can_slim_A,can_slim_N,can_slim_S,can_slim_L,can_slim_I,can_slim_M,sec13f_status,sec13f_period_prev,sec13f_period_curr,sec13f_panel_managers_prev,sec13f_panel_managers_curr,sec13f_panel_delta,sec13f_managers_curr,sec13f_cusip_curr,security_id,pinned_broadening,pinned_broadening_delta,pinned_form4,i_v1_outcome,i_v1_reason,i_v1_h0,i_v1_h1,i_v1_delta,i_v1_required_gain,i_v1_cohort_resolved,i_v1_cohort_reference,finviz_url,finviz_compare,rr_best_pattern,rr_best_timeframe,rr_best_status,rr_value,rr_entry,rr_stop,rr_target,rr_unknown_reason";
    // Every field escaped (csvRow quotes all + formula guard).
    const lines = filtered.map((s) =>
      csvRow([
        s.symbol,
        s.name,
        s.sector,
        s.indices.join("|"),
        s.close,
        s.rs?.rating ?? "",
        s.rs?.percentile ?? "",
        pivotOf(s) ?? "",
        pivotDist(s) !== null ? ((pivotDist(s) ?? 0) * 100).toFixed(2) : "",
        change20(s) !== null ? ((change20(s) ?? 0) * 100).toFixed(2) : "",
        s.volumeRatio50 ?? "",
        s.dayChangePct ?? "",
        s.gapPct ?? "",
        s.rangePct ?? "",
        s.catalystProxy.recent8k ? 1 : 0,
        s.catalystProxy.latest?.filingDate ?? "",
        s.minervini.passed,
        s.pat.pattern ?? "",
        s.pat.state,
        s.pat.pivot ?? "",
        s.pat.distPct ?? "",
        s.pat.atr14 ?? "",
        strongestCandle(s)?.nameZh ?? "",
        strongestCandle(s)?.bias ?? "",
        strongestCandle(s)?.strength ?? "",
        strongestCandle(s)?.barsAgo ?? "",
        strongestCandle(s)?.shortTrend ?? "",
        strongestCandle(s)?.macroTrend ?? "",
        strongestCandle(s) ? (strongestCandle(s)?.needsConfirm ? 1 : 0) : "",
        s.chartPat.primary?.pattern ?? "",
        s.chartPat.primary?.status ?? "",
        s.chartPat.primary?.neckline ?? "",
        s.chartPat.primary?.invalidation ?? "",
        s.chartPat.primary?.distPct ?? "",
        s.chartPat.primary?.target ?? "",
        s.structure.sr.support?.distPct ?? "",
        s.structure.sr.resistance?.distPct ?? "",
        s.structure.sr.maxTouches,
        s.structure.trendlines.map((t) => `${t.kind}:${t.direction}`).join("|"),
        s.structure.multipleTop?.level ?? "",
        s.structure.multipleTop?.touches ?? "",
        s.structure.multipleBottom?.level ?? "",
        s.structure.multipleBottom?.touches ?? "",
        s.structure.channel?.direction ?? "",
        s.structure.channel?.slopePctPer20 ?? "",
        ...["C", "A", "N", "S", "L", "I", "M"].map((k) => s.canSlim.rules[k] ?? ""),
        s.sec13f.status,
        s.sec13f.periodPrev,
        s.sec13f.periodCurr,
        s.sec13f.panelManagersPrev ?? "",
        s.sec13f.panelManagersCurr ?? "",
        s.sec13f.panelDelta ?? "",
        s.sec13f.managersCurr ?? "",
        s.sec13f.cusipCurr ?? "",
        s.securityId,
        s.pinned.broadening.outcome,
        s.pinned.broadening.outcome === "unknown" ? "" : (s.pinned.broadening.value ?? ""),
        s.pinned.form4.outcome,
        s.sec13f.iShadow.outcome,
        s.sec13f.iShadow.reason ?? "",
        s.sec13f.iShadow.h0 ?? "",
        s.sec13f.iShadow.h1 ?? "",
        s.sec13f.iShadow.delta ?? "",
        s.sec13f.iShadow.requiredGain ?? "",
        s.sec13f.iShadow.cohortResolved,
        s.sec13f.iShadow.cohortReference,
        s.finvizUrl,
        compareStatuses[s.symbol] ?? "unchecked",
        s.patternScan.bestActive?.pattern ?? "",
        s.patternScan.bestActive?.timeframe ?? "",
        s.patternScan.bestActive?.status5 ?? "",
        s.patternScan.bestActive?.rr ?? "",
        s.patternScan.bestActive?.entry ?? "",
        s.patternScan.bestActive?.stop ?? "",
        s.patternScan.bestActive?.target ?? "",
        s.patternScan.unknownReason ?? "",
      ]),
    );
    download(
      `stock-screener-${scan.data?.meta.asOf ?? "snapshot"}.csv`,
      [csvRow(head.split(",")), ...lines].join("\n"),
      "text/csv;charset=utf-8",
    );
  }

  const meta = scan.data?.meta;

  const card = (s: Stock) => {
    const dist = pivotDist(s);
    const chg = change20(s);
    const watched = watchSet.has(s.symbol);
    return (
      <article
        key={s.symbol}
        onClick={() => setSelected(s)}
        className="cursor-pointer rounded-[var(--radius)] border border-[var(--border)] bg-[var(--surface)] p-3.5 shadow-[0_2px_12px_rgba(60,50,20,.05)]"
      >
        <div className="flex items-start justify-between gap-2">
          <button
            type="button"
            aria-label={`查看 ${s.symbol} 詳情`}
            onClick={(e) => {
              e.stopPropagation();
              setSelected(s);
            }}
            className="min-h-0 text-left"
          >
            <span className="text-[17px] font-extrabold tracking-tight">{s.symbol}</span>
            <span className="ml-2 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-bold text-[var(--accent)]">
              {s.rs ? `RS ${s.rs.rating}` : "RS 未排名"}
            </span>
            <span className="ml-1.5">
              <IndexBadges indices={s.indices} />
            </span>
            <span className="mt-0.5 block max-w-[220px] truncate text-[13px] text-[var(--dim)]">
              {s.name}
            </span>
            <span className="block text-[12px] text-[var(--faint)]">
              {SECTOR_ZH[s.sector] ?? s.sector} · {s.sector}
            </span>
            {(() => {
              const vcp = patternBadge(s);
              const chart = chartBadge(s);
              const patternSlot =
                vcp && isPatternActive(s)
                  ? {
                      label: chart
                        ? `${vcp.label} · ${chart.label}`
                        : `${vcp.label}${s.pat.distPct !== null ? ` · 距樞紐 ${s.pat.distPct >= 0 ? "+" : ""}${s.pat.distPct.toFixed(2)}%` : ""}`,
                      cls: vcp.cls,
                    }
                  : (chart ?? vcp);
              const badges = [patternSlot, candleBadge(s)]
                .filter((b): b is { label: string; cls: string } => Boolean(b))
                .slice(0, 2);
              return badges.length > 0 ? (
                <span className="mt-1 flex flex-wrap gap-1">
                  {badges.map((b) => (
                    <span key={b.label} className={`inline-block rounded-full px-2 py-0.5 text-[11px] font-bold ${b.cls}`}>
                      {b.label}
                    </span>
                  ))}
                </span>
              ) : null;
            })()}
          </button>
          <button
            type="button"
            aria-label={watched ? `移除觀察 ${s.symbol}` : `加入觀察 ${s.symbol}`}
            aria-pressed={watched}
            onClick={(e) => {
              e.stopPropagation();
              toggleWatch.mutate({ symbol: s.symbol, watched: !watched });
            }}
            className={`relative min-h-9 min-w-9 rounded-full border text-lg leading-none after:absolute after:-inset-1 after:content-[''] ${
              watched
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                : "border-[var(--border)] bg-white text-[var(--faint)]"
            }`}
          >
            {watched ? "★" : "☆"}
          </button>
        </div>

        <div className="mt-2 flex items-end justify-between gap-2">
          <div>
            <div className="text-[11px] text-[var(--faint)]">收市價（{s.lastBarDate}）</div>
            <div className="text-xl font-extrabold tabular-nums">
              {fmt(s.close)}{" "}
              <span className={`text-[13px] font-bold ${(s.dayChangePct ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                {signedPct(s.dayChangePct)}
              </span>
            </div>
            <div className="text-[12px] tabular-nums text-[var(--dim)]">
              量比50 <b>{s.volumeRatio50 !== null ? `${fmt(s.volumeRatio50)}×` : "—"}</b>
              {s.catalystProxy.recent8k && (
                <span className="ml-1.5 rounded-full bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--accent)]">
                  近30日 8-K
                </span>
              )}
              {compareStatuses[s.symbol] && (
                <span className={`ml-1.5 rounded-full px-1.5 py-0.5 text-[10.5px] font-bold ${compareStatuses[s.symbol] === "match" ? "bg-[var(--green-bg)] text-[var(--green)]" : "bg-[var(--red-bg)] text-[var(--red)]"}`}>
                  Finviz {compareStatuses[s.symbol] === "match" ? "一致" : "不一致"}
                </span>
              )}
            </div>
            <div className="text-[12px] tabular-nums text-[var(--dim)]">
              距樞紐{" "}
              <b className={dist !== null && dist >= -0.03 && dist < 0 ? "text-[var(--accent)]" : ""}>
                {pct(dist, 2)}
              </b>
              {pivotOf(s) !== null && <span>（{fmt(pivotOf(s))}）</span>}
            </div>
            <div className="text-[12px] font-bold tabular-nums text-[var(--accent)]">
              {rrSummaryText(s)}
            </div>
          </div>
          <div className="text-right">
            <Sparkline data={s.spark20} />
            <div
              className={`text-[12px] font-bold tabular-nums ${
                (chg ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"
              }`}
            >
              20 日 {pct(chg)}
            </div>
          </div>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-1">
          {["C", "A", "N", "S", "L", "I", "M"].map((k) => (
            <StatusChip key={k} label={k} status={s.canSlim.rules[k] ?? "unknown"} />
          ))}
          <span className="ml-1 text-[12px] font-semibold text-[var(--dim)]">
            Minervini {s.minervini.passed}/8
          </span>
          <button
            type="button"
            aria-label={`為何命中 ${s.symbol}：逐項條件狀態`}
            onClick={(e) => { e.stopPropagation(); setWhyStock(s); }}
            className="ml-auto inline-flex min-h-9 items-center rounded-full bg-[var(--accent)] px-3.5 text-[13px] font-extrabold text-white"
          >
            為何命中？逐項睇
          </button>
          <a
            href={s.finvizUrl}
            target="_blank"
            rel="noreferrer"
            aria-label={`在 Finviz 查看 ${s.symbol}（外部連結）`}
            onClick={(e) => e.stopPropagation()}
            className="inline-flex min-h-9 items-center rounded-full border border-[var(--accent)] px-3 text-[12.5px] font-bold text-[var(--accent)]"
          >
            Finviz ↗
          </a>
        </div>
      </article>
    );
  };

  const pager = filtered.length > 25 && (
    <nav aria-label="結果分頁" className="mt-4 flex items-center justify-center gap-3">
      <button
        type="button"
        disabled={safePage <= 1}
        onClick={() => setPage(safePage - 1)}
        className="rounded-full border border-[var(--border)] bg-white px-4 font-semibold disabled:opacity-40"
      >
        上一頁
      </button>
      <span className="text-sm tabular-nums text-[var(--dim)]">
        第 {safePage} / {pageCount} 頁
      </span>
      <button
        type="button"
        disabled={safePage >= pageCount}
        onClick={() => setPage(safePage + 1)}
        className="rounded-full border border-[var(--border)] bg-white px-4 font-semibold disabled:opacity-40"
      >
        下一頁
      </button>
    </nav>
  );

  // Neon tiered screener row: Tier A always visible (ticker, price,
  // weekly %, RS, full-width 2-year weekly chart with 10/30-week MAs
  // and volume, Minervini 8-bar, CAN SLIM strip with I solid like the
  // other letters (enforced), favourite star top-right); Tier B
  // exception chips only, max
  // 2, priority Pattern > Volume > Form 4 > 13F. Unknown is "?" in
  // grey, never red.
  const weeklyChange = (s: Stock): number | null => {
    const b = s.spark20[s.spark20.length - 1];
    const a = s.spark20[s.spark20.length - 6];
    return a && b && a > 0 ? b / a - 1 : null;
  };
  const tierBChips = (s: Stock): { label: string; cls: string }[] => {
    const chips: { label: string; cls: string }[] = [];
    const vcp = patternBadge(s);
    const chart = chartBadge(s);
    const pattern = vcp && isPatternActive(s) ? vcp : chart;
    if (pattern) chips.push(pattern);
    if (s.volumeRatio50 !== null && s.volumeRatio50 >= 1.5)
      chips.push({ label: `量比 ${fmt(s.volumeRatio50)}×`, cls: "bg-[var(--accent-soft)] text-[var(--accent)]" });
    else if (s.volumeRatio50 !== null && s.volumeRatio50 <= 0.5)
      chips.push({ label: `量縮 ${fmt(s.volumeRatio50)}×`, cls: "bg-[var(--grey-bg)] text-[var(--dim)]" });
    if (s.pinned.form4.outcome === "pass")
      chips.push({ label: "Form 4 內部買入", cls: "bg-[var(--green-bg)] text-[var(--green)]" });
    if (s.sec13f.iShadow.outcome === "pass")
      chips.push({ label: "13F 機構擴闊", cls: "bg-[var(--green-bg)] text-[var(--green)]" });
    return chips.slice(0, 2);
  };
  const compactCard = (s: Stock) => {
    const watched = watchSet.has(s.symbol);
    const wk = weeklyChange(s);
    const chips = tierBChips(s);
        const weeklyBars = weeklyQ.data?.charts[s.symbol] as WeeklyBar[] | undefined;
    return (
      <article
        key={s.symbol}
        onClick={() => setSelected(s)}
        className="cursor-pointer rounded-[var(--radius)] border border-[var(--border)] bg-[var(--surface)] px-3 py-3 shadow-[0_2px_12px_rgba(60,50,20,.05)]"
      >
        <div className="flex items-start justify-between gap-2">
          <button
            type="button"
            aria-label={`查看 ${s.symbol} 詳情`}
            onClick={(e) => { e.stopPropagation(); setSelected(s); }}
            className="min-h-0 min-w-0 text-left"
          >
            <span className="flex flex-wrap items-center gap-1.5">
              <span className="text-[17px] font-extrabold tracking-tight">{s.symbol}</span>
              <span className="rounded-full bg-[var(--accent-soft)] px-1.5 py-0.5 text-[11px] font-bold text-[var(--accent)]">
                {s.rs ? `RS ${s.rs.rating}` : "RS ?"}
              </span>
              <IndexBadges indices={s.indices} />
            </span>
            <span className="mt-0.5 block max-w-[240px] truncate text-[12.5px] text-[var(--dim)]">{s.name}</span>
            <span className="mt-0.5 block tabular-nums">
              <b className="text-[16px]">{fmt(s.close)}</b>{" "}
              <span className={`text-[13px] font-bold ${wk === null ? "text-[var(--faint)]" : wk >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                週 {pct(wk)}
              </span>
            </span>
          </button>
          <button
            type="button"
            aria-label={watched ? `移除收藏 ${s.symbol}（觀察名單）` : `加入收藏 ${s.symbol}（觀察名單）`}
            aria-pressed={watched}
            onClick={(e) => {
              e.stopPropagation();
              toggleWatch.mutate({ symbol: s.symbol, watched: !watched });
            }}
            className={`min-h-11 min-w-11 shrink-0 rounded-full border text-[20px] leading-none ${
              watched
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                : "border-[var(--border)] bg-white text-[var(--faint)]"
            }`}
          >
            {watched ? "★" : "☆"}
          </button>
        </div>
        <div className="mt-1.5">
          {weeklyBars && weeklyBars.length > 0 ? (
            <WeeklyChart symbol={s.symbol} bars={weeklyBars} />
          ) : (
            <div
              className="flex w-full items-center justify-center rounded-lg bg-[var(--surface-low)] text-[12.5px] text-[var(--faint)]"
              style={{ aspectRatio: "360 / 190" }}
              role="status"
              aria-label={weeklyQ.isError ? `${s.symbol} 週線圖載入失敗` : `${s.symbol} 週線圖載入中`}
            >
              {weeklyQ.isError ? "週線圖載入失敗，撳入詳情睇日線圖" : "載入兩年週線圖…"}
            </div>
          )}
        </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span
              className="inline-flex items-center gap-1"
              role="img"
              aria-label={`Minervini 通過 ${s.minervini.passed}/8`}
              title={`Minervini 趨勢模版 ${s.minervini.passed}/8`}
            >
              <span className="text-[11px] font-bold text-[var(--dim)]">M</span>
              <span className="inline-flex gap-[2px]">
                {Object.values(s.minervini.rules).map((st, i) => (
                  <span key={i} className={`h-2.5 w-[7px] rounded-[2px] ${st === "pass" ? "bg-[var(--green)]" : st === "fail" ? "bg-[var(--red)] opacity-55" : "bg-[#c9c2b4]"}`} />
                ))}
              </span>
              <span className="text-[11.5px] font-bold tabular-nums text-[var(--dim)]">{s.minervini.passed}/8</span>
            </span>
            <span
              className="inline-flex items-center gap-0.5"
              aria-label={`CAN SLIM ${["C", "A", "N", "S", "L", "I", "M"].map((k) => `${k} ${s.canSlim.rules[k] === "pass" ? "通過" : s.canSlim.rules[k] === "fail" ? "不符合" : "待補"}`).join("、")}`}
            >
              {["C", "A", "N", "S", "L", "I", "M"].map((k) => (
                <StatusChip key={k} label={k} status={s.canSlim.rules[k] ?? "unknown"} />
              ))}
            </span>
          </div>
          <div className="mt-1.5 text-[12px] font-bold tabular-nums text-[var(--accent)]">
            {rrSummaryText(s)}
            {s.patternScan.bestActive && (
              <span className="font-semibold text-[var(--dim)]">
                {" "}· 入場 {fmt(s.patternScan.bestActive.entry)} 止蝕 {fmt(s.patternScan.bestActive.stop)} 目標 {fmt(s.patternScan.bestActive.target)}
              </span>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1">
            {chips.map((b) => (
              <span key={b.label} className={`inline-block max-w-full truncate rounded-full px-2 py-0.5 text-[11px] font-bold ${b.cls}`}>
                {b.label}
              </span>
            ))}
            {chips.length < 2 && compareStatuses[s.symbol] && (
              <span className={`rounded-full px-1.5 py-0.5 text-[10.5px] font-bold ${compareStatuses[s.symbol] === "match" ? "bg-[var(--green-bg)] text-[var(--green)]" : "bg-[var(--red-bg)] text-[var(--red)]"}`}>
                Finviz {compareStatuses[s.symbol] === "match" ? "一致" : "不一致"}
              </span>
            )}
            <span className="ml-auto inline-flex items-center gap-1">
              <button
                type="button"
                aria-label={`為何命中 ${s.symbol}：逐項條件狀態`}
                onClick={(e) => { e.stopPropagation(); setWhyStock(s); }}
                className="inline-flex min-h-8 items-center rounded-full px-2 text-[12px] font-bold text-[var(--accent)]"
              >
                為何命中？
              </button>
              <a
                href={s.finvizUrl}
                target="_blank"
                rel="noreferrer"
                aria-label={`在 Finviz 查看 ${s.symbol}（外部連結）`}
                onClick={(e) => e.stopPropagation()}
                className="inline-flex min-h-8 items-center rounded-full px-2 text-[12px] font-bold text-[var(--dim)]"
              >
                Finviz ↗
              </a>
            </span>
          </div>
      </article>
    );
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] text-[var(--text)]">
      <style>{`.preset{border:1px solid var(--accent);background:#fff;color:var(--accent);font-weight:700;border-radius:999px;padding:6px 12px;font-size:13px}`}</style>
      <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[rgba(252,249,245,.96)] pt-safe backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-[var(--green)]" />
            <div className="min-w-0">
              <h1 className="truncate text-[17px] font-extrabold leading-tight">市況儀錶板</h1>
              <p
                className="truncate font-mono text-[11px] tabular-nums text-[var(--dim)]"
                title={
                  meta && live
                    ? `篩選快照 asOf ${meta.asOf}，刷新更新情緒、指數、升/跌/量異動榜與 Cboe 大市波幅；最後刷新 ${fmtRefreshedAt(live.refreshedAt)}`
                    : undefined
                }
              >
                {meta
                  ? live
                    ? `更新 ${fmtRefreshedAt(live.refreshedAt)}`
                    : `${meta.asOf.slice(5)} 快照 · ${meta.universeDetail.unionCount} 檔 · 非即時`
                  : "載入中…"}
              </p>
            </div>
            <InfoButton title="關於此面板">
              <p>美股篩選池為標普500（SPX 503）∪ 納指100（NDX 101）∪ 道指30（DJI 30）去重合併共 {meta?.universeDetail.unionCount ?? 518} 檔，每檔標明指數成分（可重疊）。Muse RS 為合併池內排名，非官方 IBD 評級{meta ? `（覆蓋 ${meta.counts["rsEligible"]}/${meta.counts["universeSize"]}）` : ""}；排名池已由舊快照的標普500擴大至合併池，RS 評級與舊快照不可直接比較。</p>
              <p>M 市場代理（收市 &gt; SMA50 &gt; SMA200）目前{meta?.marketProxy.closeAboveSma50AboveSma200 ? "已通過" : "未通過"}，屬本地代理，非 IBD 市場確認。</p>
              <p>篩選快照 asOf {meta?.asOf}，刷新更新情緒與指數（CNN Fear &amp; Greed＋大市指數）、異動升幅／跌幅／成交量榜（Yahoo 即時全市場）同大市波幅（Cboe VIX9D／VIX／VIX3M 日線）：撳頂部刷新掣手動更新，唔會自動刷新；篩選、其他異動類別、RS、行業數據維持快照，Derived 維持快照日期。Finviz 僅作外部比對，本頁不抓取 Finviz 數據。不構成投資建議。</p>
            </InfoButton>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              aria-label="手動刷新情緒、指數、異動榜與大市波幅"
              disabled={refreshLive.isPending}
              onClick={() => refreshLive.mutate()}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] bg-white px-2.5 text-[12.5px] font-extrabold text-[var(--accent)] disabled:opacity-60"
            >
              <span
                aria-hidden
                className={refreshLive.isPending ? "inline-block animate-spin" : "inline-block"}
              >
                ↻
              </span>
              <span className="hidden min-[420px]:inline">
                {refreshLive.isPending ? "刷新中…" : "刷新"}
              </span>
            </button>
            <HeaderSelector
              label="語言"
              current="繁中"
              options={[
                { label: "繁體中文", current: true },
                { label: "English", disabledNote: "尚未開通" },
                { label: "简体中文", disabledNote: "尚未開通" },
              ]}
            />
            <HeaderSelector
              label="市場"
              current="US 美股"
              options={[
                { label: "US 美股", current: true },
                { label: "HK 港股", disabledNote: "尚未開通" },
                { label: "環球市場", disabledNote: "尚未開通" },
              ]}
            />
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 pb-28 pt-4">
        {notice && (
          <p role="alert" className="mb-3 rounded-xl bg-[var(--red-bg)] px-3 py-2 text-sm text-[var(--red)]">
            {notice}
          </p>
        )}
        {liveQ.isError && (
          <div role="alert" className="mb-3 flex flex-wrap items-center gap-2 rounded-xl bg-[var(--red-bg)] px-3 py-2 text-sm text-[var(--red)]">
            <span>即時刷新狀態載入失敗，情緒／指數／異動榜暫顯示快照值（唔係已刷新）。</span>
            <button type="button" onClick={() => liveQ.refetch()}
              className="min-h-8 rounded-full border border-[var(--red)] px-3 font-bold">
              重試
            </button>
          </div>
        )}
        {compare.isError && (
          <div role="alert" className="mb-3 flex flex-wrap items-center gap-2 rounded-xl bg-[var(--red-bg)] px-3 py-2 text-sm text-[var(--red)]">
            <span>Finviz 比對狀態載入失敗，暫顯示為未比對（已儲存嘅標記未必係咁）。</span>
            <button type="button" onClick={() => compare.refetch()}
              className="min-h-8 rounded-full border border-[var(--red)] px-3 font-bold">
              重試
            </button>
          </div>
        )}
        {watch.isError && tab !== "watch" && (
          <div role="alert" className="mb-3 flex flex-wrap items-center gap-2 rounded-xl bg-[var(--red-bg)] px-3 py-2 text-sm text-[var(--red)]">
            <span>觀察名單載入失敗，名單檔數暫不可信（唔代表名單係空）。</span>
            <button type="button" onClick={() => watch.refetch()}
              className="min-h-8 rounded-full border border-[var(--red)] px-3 font-bold">
              重試
            </button>
          </div>
        )}
        {scan.isPending && <p className="py-16 text-center text-[var(--dim)]">載入掃描快照中…</p>}
        {scan.error && (
          <div className="py-16 text-center">
            <p className="text-[var(--red)]">掃描快照載入失敗。</p>
            <button type="button" onClick={() => scan.refetch()} className="mt-3 rounded-full bg-[var(--accent)] px-4 font-bold text-white">
              重新載入
            </button>
          </div>
        )}

        {scan.data && tab === "overview" && meta && (
          <div className="mx-auto max-w-4xl space-y-3">
            <section className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5" aria-label="功能一覽">
              <h2 className="text-[15px] font-extrabold">功能一覽（撳去嗰度）</h2>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
                <button type="button"
                  aria-label="前往形態掃描：形態 grid、多週期、狀態同相似度篩選、個股 RR"
                  onClick={() => document.getElementById("pattern-scan")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  className="rounded-xl border border-[var(--accent)] bg-[var(--accent-soft)] px-3 py-2 text-left">
                  <span className="block text-[13.5px] font-extrabold text-[var(--accent)]">形態掃描 ↓</span>
                  <span className="block text-[12px] text-[var(--dim)]">65 種形態 grid · 日／週／月線 · 撳形態睇股票同 RR，喺呢頁下方</span>
                </button>
                <button type="button"
                  aria-label="前往大市波幅卡：VIX9D、VIX、VIX3M 期權隱含波幅"
                  onClick={() => document.getElementById("market-volatility")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  className="rounded-xl border border-[var(--accent)] bg-[var(--accent-soft)] px-3 py-2 text-left">
                  <span className="block text-[13.5px] font-extrabold text-[var(--accent)]">大市波幅 ↓</span>
                  <span className="block text-[12px] text-[var(--dim)]">VIX9D／VIX／VIX3M 三個期限，喺呢頁下方</span>
                </button>
                <button type="button"
                  aria-label="前往篩選工具：四態評估計數同每張結果卡嘅為何命中"
                  onClick={() => setTab("screen")}
                  className="rounded-xl border border-[var(--accent)] bg-white px-3 py-2 text-left">
                  <span className="block text-[13.5px] font-extrabold text-[var(--accent)]">四態評估＋為何命中 →</span>
                  <span className="block text-[12px] text-[var(--dim)]">篩選工具：結果上方有計數，每張卡有「為何命中」掣</span>
                </button>
                <button type="button"
                  aria-label="前往數據功能狀態：邊啲開咗、邊啲停咗，包括個股期權鏈"
                  onClick={() => document.getElementById("data-status")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  className="rounded-xl border border-[var(--accent)] bg-white px-3 py-2 text-left">
                  <span className="block text-[13.5px] font-extrabold text-[var(--accent)]">數據功能狀態 ↓</span>
                  <span className="block text-[12px] text-[var(--dim)]">邊啲開咗／停咗（個股期權鏈已停用），喺呢頁最底</span>
                </button>
                <button type="button"
                  aria-label="前往全市場機構持股報告：Python SEC 13F 全市場 primary，I v1 enforced ledger"
                  onClick={() => document.getElementById("holders-distribution")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  className="rounded-xl border border-[var(--accent)] bg-white px-3 py-2 text-left">
                  <span className="block text-[13.5px] font-extrabold text-[var(--accent)]">全市場機構持股報告 ↓</span>
                  <span className="block text-[12px] text-[var(--dim)]">Python 全市場 13F（25,630 CUSIP）primary；I v1 enforced 通過 {meta?.institutional.iShadow.pass}／未通過 {meta?.institutional.iShadow.fail}／未知 {meta?.institutional.iShadow.unknown}（operator 決定，gate 未過）</span>
                </button>
              </div>
            </section>
            {/* F&G above the index card, per user request; ⓘ tooltip kept. */}
            <SentimentCard meta={meta} live={live} />
            <IndicesCard meta={meta} live={live} />
            <div id="market-volatility" className="scroll-mt-24">
              <VolatilityCard volatility={volatility} />
            </div>
            <QuickScreenerCard
              meta={meta}
              stats={stats}
              watchCount={watchStocks.length}
              iPoolPass={iPool.pass}
              onShortcut={applyShortcut}
              onWatch={() => setTab("watch")}
            />
            <ChangesCard meta={meta} rows={rows} signals={patternSignals} onSelect={setSelected}
              watchEntries={watch.data?.entries ?? []} />
            <MoversTop3 meta={meta} rows={rows} live={live} onSelect={setSelected} onAll={goMovers} />
            <RsTop3 meta={meta} rows={rows} onSelect={setSelected} onSector={applySector} onAll={goMovers} />
            <SectorHeatmap meta={meta} onSector={applySector} />
            <section className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="形態偵測摘要">
              <h2 className="mb-3 flex flex-wrap items-center gap-2 font-bold">
                形態偵測
                <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">未驗證 · 非買入建議</span>
                <InfoButton title="形態偵測說明">
                  <p>VCP／杯柄（muse.patterns.v1）：VCP 條件為首次收縮 ≥ 3%、末次 ≤ 10%、末低點距今 ≤ 25 交易日、高點落差 ≤ 15%（暫定，待前向驗證）。參數未經回測驗證，候選僅為結構篩選結果，非買入建議；突破須待收市確認及量能配合。</p>
                  <p>蠟燭形態（muse.candle.v2，近 3 日：bias＋短線／宏觀趨勢標籤＋待確認標記，新增大陽／大陰燭、倒錘頭／吊人、三白兵／三黑鴉）與圖表主形態（muse.chart_patterns.v2：雙底／雙頂、頭肩、三角形、旗形含高而緊旗形、楔形、擴散、管狀、島形反轉、通道、矩形；頸線／失效價／量度目標見詳情）為描述性偵測，未經回測驗證；屬結構描述，非交易訊號。各標籤並列，唔合成單一分數。</p>
                  <p>K 線圖全池已備 {meta?.chartCoverage ?? 518} 檔，詳情逐檔懶載入。形態前向記錄 {meta?.patternEvents.totalEvents ?? 0} 個唯一 VCP setup（累計前向記錄，唔係今次掃描活躍數；候選 {countByCanonicalPatState(meta?.patternEvents.byState, "candidate")} 個 setup、弱量突破 {countByCanonicalPatState(meta?.patternEvents.byState, "weak_breakout")} 個、確認突破 {countByCanonicalPatState(meta?.patternEvents.byState, "confirmed")} 個；舊 event key 含掃描日期造成嘅 {meta?.patternEvents.duplicatesMerged ?? 0} 條重複已合併，firstSeen 保留最早 {meta?.patternEvents.firstSeenEarliest ?? "—"}），前向紙上追蹤滿 20 日已成熟 {meta?.patternEvents.paperMatured20d ?? 0} 個。可在篩選工具用預設篩選一撳注入條件，或喺自訂篩選逐項加 Minervini／CAN SLIM／圖表形態／燭台等條件。</p>
                </InfoButton>
              </h2>
              <dl className="grid grid-cols-3 gap-2 text-center tabular-nums sm:grid-cols-6">
                {([
                  [formatCount(patternSummary.vcpCandidate), `VCP 候選${stats.vcpCandidateSymbols.length ? ` ${stats.vcpCandidateSymbols.join("·")}` : ""}`],
                  [formatCount(patternSummary.cupCandidate), "杯柄候選"],
                  [formatCount(patternSummary.confirmed), "VCP／杯柄確認突破"],
                  [formatCount(patternSummary.weak), "VCP／杯柄弱量突破"],
                  [formatCount(patternSummary.similar), "VCP／杯柄相似・非升勢"],
                  [formatCount(patternSummary.patInvalidated), "VCP／杯柄已失效"],
                  [formatCount(patternSummary.patExtended), "VCP／杯柄已延伸"],
                  [formatCount(patternSummary.patInsufficient), "數據不足"],
                  [formatCount(patternSummary.noSetup), "無形態"],
                  [formatCount(patternSummary.candleStocks), `有蠟燭訊號（近3日 · ${formatCount(patternSummary.candleSignals)}）`],
                  [formatCount(patternSummary.chartCandidate), "圖表候選（主形態）"],
                  [formatCount(patternSummary.chartConfirmedInclExtended), "圖表確認（主形態・含已延伸）"],
                ] as [string, string][]).map(([n, label]) => (
                  <div key={label} className="rounded-xl bg-[var(--bg)] px-2 py-2">
                    <dd className="text-lg font-extrabold">{n}</dd>
                    <dt className="text-[11px] leading-tight text-[var(--dim)]">{label}</dt>
                  </div>
                ))}
              </dl>
              {(() => { const v = reconcileVcp(patternSignals); return (
                <p className="mt-2 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                  VCP 對數（同一投影）：活躍 {formatCount(v.active)} = 候選 {v.candidate.count} + 弱量 {v.weak.count} + 確認 {v.confirmed.count}；
                  全部 VCP {formatCount(v.allPat)} = 活躍 {v.active.count} + 相似・非升勢 {v.similar.count} + 已失效 {v.invalidated.count}。
                  下方形態掃描 grid 嘅 VCP 係 v4 shadow 日線訊號：合約（相似度 ≥0）{formatCount(v.gridDailyContract)}，
                  預設顯示（≥60）{formatCount(v.gridDailyDisplay)}，其中趨勢門檻未過 {formatCount(v.gridTrendGateFail)} 喺 grid 狀態會讀作形成中／剛突破／已延伸——同上方活躍數唔係同一計數，唔好直接對比。
                </p> ); })()}
              <button type="button" className="preset mt-3" onClick={() => applyShortcut("patternActive")}>
                只看形態候選／突破（{formatCount(patternSummary.patternActive)}）
              </button>
            </section>

            <PatternScanCard rows={rows} signals={patternSignals} onSelect={setSelected} />

            <div>
              <section className="min-w-0 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="行業分佈">
                <h2 className="mb-3 font-bold">行業分佈（GICS）</h2>
                <ul className="space-y-1.5">
                  {sectors.map(([sector, count]) => (
                    <li key={sector}>
                      <button
                        type="button"
                        aria-label={`篩選行業 ${SECTOR_ZH[sector] ?? sector}，${count} 檔`}
                        onClick={() => applySector(sector)}
                        className="flex min-h-9 w-full min-w-0 items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-[var(--bg)]"
                      >
                        <span className="w-20 shrink-0 font-semibold">{SECTOR_ZH[sector] ?? sector}</span>
                        <span className="min-w-0 flex-1 truncate text-[12px] text-[var(--faint)]">{sector}</span>
                        <span className="h-2 rounded-full bg-[var(--accent)]" style={{ width: `${Math.max(6, (count / (sectors[0]?.[1] ?? 1)) * 44)}px` }} />
                        <b className="w-8 text-right tabular-nums">{count}</b>
                      </button>
                    </li>
                  ))}
                </ul>
                
              </section>

            </div>

            <HoldersDistributionCard institutional={meta?.institutional} iPool={iPool} />
            <section id="data-status" className="flex scroll-mt-24 flex-wrap items-center gap-2 rounded-[var(--radius)] border border-[var(--border)] bg-white px-4 py-3" aria-label="數據功能狀態與來源">
              <h2 className="text-[17px] font-extrabold">數據功能狀態與來源</h2>
              <span className="text-[12.5px] tabular-nums text-[var(--dim)]">邊啲開咗、邊啲停咗 · {meta?.asOf} 篩選快照 · {meta?.universeDetail.unionCount} 檔 · 非投資建議</span>
              <CapabilityBadges meta={meta} live={live} volatility={volatility} iPool={iPool} />
              <InfoButton title="數據功能狀態與來源說明">
                <p>掃描日期 {meta?.asOf}；成分快照：{meta?.constituents.source}（{meta?.constituents.snapshotDate}，非 point-in-time 歷史成分）。篩選池為標普500（503）∪ 納指100（101）∪ 道指30（30）去重合併 {meta?.universeDetail.unionCount} 檔，成分可重疊（標普∩納指 {meta?.universeDetail.overlap["SPX&NDX"]} 檔、道指全數同時屬標普）；相對標普新增 {meta?.universeDetail.newVsSpx.length} 檔（{meta?.universeDetail.newVsSpx.join("、")}）。</p>
                <p>{meta?.universeDetail.rsMethodologyNote}</p>
                <p>EPS 為 SEC EDGAR GAAP 攤薄 EPS（單季披露值，不推導 Q4）；S 有三種模式（50 日收市新高代理、形態樞紐、確認突破 5 日內），詳情逐項列明。</p>
                <p>N：近 30 日 8-K 申報（{meta?.catalystProxyCount} 檔）只作已核實申報事件證據，非催化證明，N 仍待補；I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）：I v1（i.public_13f_broadening.v1）結果就係正式 I，2026Q2→Q3 ledger 通過 {meta?.institutional.iShadow.pass}／未通過 {meta?.institutional.iShadow.fail}／未知 {meta?.institutional.iShadow.unknown}（OKE、XOM artifact，VYLR 無對照；現池 {iPool.pass}／{iPool.fail}／{iPool.unknown}，ANT／MDLN 亦未知），未知永不迫做 pass/fail。個股詳情逐檔顯示、篩選工具可用「I 機構支持」條件篩；完整通過要七項全 pass，本次快照 M 全池未通過，所以仍然 0 檔。機構持股已轉 Python 全市場計算（7,355,995 行、25,630 CUSIP、comparable panel 8,794），唔再由 UI 逐檔觸發；Yahoo 只作 scheduler-only fallback／描述。個股詳情另有 SEC EDGAR 基本面（收入／利潤率／ROE／FCF／流動比率等，逐檔懶載入、快取 7 日（跟申報／報告節奏））同 Form 4 內部人交易代理（已標明代理、非機構持倉，唔計入 I）。</p>
                <p>Finviz 連結僅供外部比對，本頁不抓取 Finviz 數據，比對結果由你人手標記並存伺服器。CNN Fear &amp; Greed 為預設主讀數（讀數日期見情緒卡，掃描 asOf {meta?.asOf}）；自計 Derived（Replica）只作 fallback／對照，維持快照日期。</p>
                <p>篩選快照 asOf {meta?.asOf}，刷新更新情緒、指數與異動升幅／跌幅／成交量榜（Yahoo 即時全市場）：撳頂部刷新掣手動更新，唔會自動刷新，刷新結果存伺服器、重載保留；其他異動類別、RS、行業維持快照。形態（VCP／杯柄、蠟燭、圖表）參數未經回測驗證，候選非買入建議；內容不構成投資建議。</p>
              </InfoButton>
            </section>
          </div>
        )}

                {scan.data && tab === "movers" && meta && (
          <MoversTab
            meta={meta}
            rows={rows}
            live={live}
            category={moverCategory}
            onCategoryChange={setMoverCategory}
            onSelect={setSelected}
            onSector={applySector}
            watchSet={watchSet}
            onToggleWatch={(symbol, watched) =>
              toggleWatch.mutate({ symbol, watched })
            }
            watchPending={false}
          />
        )}

{scan.data && tab === "screen" && (
          <div className="space-y-2.5">
            {/* Neon: filter collapsed into a sticky top bar; applied
                conditions stay visible as removable chips, the full
                preset/custom panel opens as a bottom sheet. */}
            <div
              className="sticky z-20 -mx-4 border-b border-[var(--border)] bg-[rgba(252,249,245,.97)] px-4 pb-2 pt-1 backdrop-blur"
              style={{ top: "calc(61px + env(safe-area-inset-top, 0px))" }}
            >
              <div className="flex items-center gap-2">
                <div className="relative min-w-0 flex-1">
                  <input
                    aria-label="搜尋代號、名稱、行業或指數"
                    type="search"
                    placeholder="搜尋代號、名稱、行業或指數"
                    value={applied.search}
                    onChange={(e) => {
                      setApplied({ ...applied, search: e.target.value });
                      setPage(1);
                    }}
                    className="w-full rounded-full border border-[var(--border)] bg-white px-4 pr-10 text-[15px]"
                  />
                  {applied.search && (
                    <button
                      type="button"
                      aria-label="清除搜尋"
                      onClick={() => {
                        setApplied({ ...applied, search: "" });
                        setPage(1);
                      }}
                      className="absolute right-1 top-1/2 min-h-9 min-w-9 -translate-y-1/2 rounded-full text-[var(--dim)]"
                    >
                      ✕
                    </button>
                  )}
                </div>
                <button
                  type="button"
                  aria-label={condCount > 0 ? `開啟篩選，已套用 ${condCount} 項條件` : "開啟篩選"}
                  aria-haspopup="dialog"
                  onClick={() => setFilterOpen(true)}
                  className="min-h-11 shrink-0 rounded-full bg-[var(--accent)] px-4 font-extrabold text-white"
                >
                  篩選{condCount > 0 ? ` · ${condCount}` : ""}
                </button>
              </div>
              {condCount > 0 && (
                <div className="mt-1.5 flex gap-1.5 overflow-x-auto pb-0.5" aria-label="已套用條件">
                  {sortedCondEntries(conds).map(([id, e]) => {
                    const def = COND_BY_ID.get(id);
                    if (!def) return null;
                    return (
                      <span key={id} className="inline-flex min-h-8 shrink-0 items-center gap-1 rounded-full border border-[var(--accent)] bg-[var(--accent-soft)] py-0.5 pl-2.5 pr-1 text-[12px] font-bold text-[var(--accent)]">
                        <button
                          type="button"
                          aria-label={`編輯條件 ${def.fmt(e.value)}`}
                          onClick={() => setFilterOpen(true)}
                          className="min-h-7 whitespace-nowrap"
                        >
                          {def.fmt(e.value)}
                        </button>
                        <button
                          type="button"
                          aria-label={`移除條件 ${def.label}`}
                          onClick={() => {
                            const next = { ...conds };
                            delete next[id];
                            setConds(next);
                            setPage(1);
                          }}
                          className="relative min-h-7 min-w-7 rounded-full bg-white/70 font-extrabold after:absolute after:-inset-1 after:content-['']"
                        >
                          ✕
                        </button>
                      </span>
                    );
                  })}
                  <button
                    type="button"
                    aria-label="清除全部條件"
                    onClick={() => { setConds({}); setPage(1); }}
                    className="min-h-8 shrink-0 rounded-full border border-[var(--border)] bg-white px-3 text-[12px] font-bold text-[var(--dim)]"
                  >
                    清除全部
                  </button>
                </div>
              )}
            </div>

            {filterOpen && (
              <Modal label="篩選條件" onClose={() => setFilterOpen(false)}
                className="fixed inset-0 z-40">
                <div className="absolute inset-x-0 bottom-0 mx-auto max-h-[88dvh] max-w-3xl overflow-y-auto overscroll-contain rounded-t-3xl bg-[var(--bg)] px-4 pb-safe pt-3 shadow-2xl">
                  <div className="sticky top-0 z-10 -mx-4 flex items-center justify-between gap-2 bg-[var(--bg)] px-4 pb-2">
                    <h2 className="text-[16px] font-extrabold">
                      篩選{condCount > 0 ? ` · ${condCount} 項條件` : ""}
                    </h2>
                    <button
                      type="button"
                      aria-label={`完成篩選，查看 ${filtered.length} 檔結果`}
                      onClick={() => setFilterOpen(false)}
                      className="min-h-11 rounded-full bg-[var(--accent)] px-4 font-extrabold text-white"
                    >
                      完成 · 睇 {filtered.length} 檔
                    </button>
                  </div>
                  <ScreenerPanel
                    rows={rows}
                    conds={conds}
                    resultCount={filtered.length}
                    history={history}
                    onHistory={setHistory}
                    onConds={(next) => { setConds(next); setPage(1); }}
                  />
                  <div className="h-4" />
                </div>
              </Modal>
            )}

            <section className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 rounded-[var(--radius)] border border-[var(--border)] bg-white px-3.5 py-2.5" aria-label="結果排序與匯出">
              <span className="text-[14px]">
                結果 <b className="text-lg tabular-nums">{filtered.length}</b> 檔
                <span className="text-[var(--dim)]"> / {stats.total}</span>
              </span>
              {fourCounts && (
                <span className="text-[12px] tabular-nums text-[var(--dim)]" aria-label="四態評估計數">
                  通過 <b className="text-[var(--green)]">{fourCounts.pass}</b> · 不符合{" "}
                  <b className="text-[var(--red)]">{fourCounts.fail}</b> · 待補{" "}
                  <b>{fourCounts.unknown}</b> · 不適用 <b>{fourCounts.na}</b>
                  <span className="text-[var(--faint)]">（全池 {fourCounts.denominator}）</span>
                </span>
              )}
              <InfoButton title="點睇結果行">
                <p>每張卡右上角 ☆ 係收藏掣，撳一下加入／移除觀察名單。M 八格係 Minervini 趨勢模版逐項（綠通過、紅不符合、灰 ? 待補）；CAN SLIM 逐字同理，I 同其他字母一樣實心顯示、入通過計數（I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）；未知灰色 ?，唔當不符合）。</p>
                <p>例外 chip 最多兩個，優先次序：形態 ＞ 量比異常（≥1.5× 或 ≤0.5×）＞ Form 4 內部買入 ＞ 13F 機構擴闊。週% 係近 5 個交易日變化；圖表係兩年週線（每柱一週），藍線 10 週均線、橙線 30 週均線，底部係每週成交量，最後一柱係本週至今（至快照日，顏色較淡、量未完整）。歷史不足 30 週嘅股票未有 30 週均線，圖上會標明。</p>
                <p>四態評估：每檔以目前條件逐項評估，整體 AND 合併——任一不符合即不符合，否則任一待補即待補，否則任一不適用即不適用，全部通過先入結果。待補同不適用唔會靜默當通過。撳「為何命中？」睇逐項觀察值同門檻。</p>
              </InfoButton>
              <span className="inline-flex flex-wrap items-center gap-x-2 text-[11.5px] font-semibold text-[var(--dim)]" aria-label="週線圖圖例：藍線 10 週均線，橙線 30 週均線，底部成交量，最後一柱本週至今">
                <span><span aria-hidden className="mr-1 inline-block h-[3px] w-4 rounded align-middle" style={{ background: "#2456a6" }} />10週均線</span>
                <span><span aria-hidden className="mr-1 inline-block h-[3px] w-4 rounded align-middle" style={{ background: "#d97706" }} />30週均線</span>
                <span>底：週成交量</span>
              </span>
              <label className="ml-auto flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--dim)]">
                排序
                <select
                  aria-label="排序"
                  value={applied.sort}
                  onChange={(e) => { setApplied({ ...applied, sort: e.target.value }); setPage(1); }}
                  className="rounded-lg border border-[var(--border)] bg-white px-2 text-[13px] text-[var(--text)]"
                >
                  {SORT_OPTIONS.map(([k, label]) => (
                    <option key={k} value={k}>{label}</option>
                  ))}
                  <option value="day-desc">日漲跌高至低</option>
                  <option value="volratio-desc">量比50高至低</option>
                </select>
              </label>
              <button
                type="button"
                onClick={exportCsv}
                disabled={filtered.length === 0}
                className="min-h-9 rounded-full border border-[var(--border)] bg-white px-3.5 text-[13px] font-semibold disabled:opacity-40"
              >
                匯出 CSV
              </button>
            </section>

            {filtered.length === 0 ? (
              <div className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-6 text-center">
                <p className="font-bold">沒有符合目前條件的股票</p>
                <p className="mx-auto mt-2 max-w-xl text-sm leading-relaxed text-[var(--dim)]">
                  疊加多個預設或條件容易收窄至 0 檔。請移除上方條件 chips，
                  或撳「篩選」放寬條件。CAN SLIM 完整通過目前 0 檔（七項要全 pass，本次快照 M 全池未通過；I 已 enforced，通過 {iPool.pass} 檔可喺篩選工具用「I 機構支持」另行篩選），屬證據狀態，不是程式錯誤。
                </p>
              </div>
            ) : (
              <>
                {(() => {
                  // Sector-grouped preview: sticky sector headers, rows
                  // keep the chosen sort inside each sector; sectors with
                  // more hits first. Portrait 1/row, landscape 2, xl 3.
                  const totals = new Map<string, number>();
                  for (const s of filtered) totals.set(s.sector, (totals.get(s.sector) ?? 0) + 1);
                  const groups = new Map<string, Stock[]>();
                  for (const s of pageRows) {
                    const g = groups.get(s.sector);
                    if (g) g.push(s); else groups.set(s.sector, [s]);
                  }
                  const ordered = [...groups.entries()].sort(
                    (a, b) => (totals.get(b[0]) ?? 0) - (totals.get(a[0]) ?? 0) || a[0].localeCompare(b[0]),
                  );
                  return ordered.map(([sector, group]) => (
                    <section key={sector} aria-label={`${SECTOR_ZH[sector] ?? sector} ${totals.get(sector) ?? group.length} 檔`}>
                      <h3
                        className="sticky z-10 -mx-4 flex items-baseline gap-2 border-b border-[var(--border)] bg-[rgba(252,249,245,.97)] px-4 py-1.5 backdrop-blur"
                        style={{ top: `calc(${condCount > 0 ? 150 : 114}px + env(safe-area-inset-top, 0px))` }}
                      >
                        <span className="text-[14px] font-extrabold">{SECTOR_ZH[sector] ?? sector}</span>
                        <span className="text-[11.5px] text-[var(--faint)]">{sector}</span>
                        <span className="ml-auto text-[12px] font-bold tabular-nums text-[var(--dim)]">
                          {totals.get(sector) ?? group.length} 檔
                        </span>
                      </h3>
                      <div className="mt-2 grid grid-cols-1 gap-2 landscape:grid-cols-2 landscape:xl:grid-cols-3">
                        {group.map(compactCard)}
                      </div>
                    </section>
                  ));
                })()}
                {pager}
              </>
            )}
          </div>
        )}

        {scan.data && tab === "watch" && (
          <section aria-label="觀察名單" className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5">
              <span className="text-[15px]">
                觀察名單 <b className="text-xl tabular-nums">{watchStocks.length}</b> 檔
              </span>
<span className="text-[12.5px] text-[var(--dim)]">{meta?.asOf} 快照</span>
              <button
                type="button"
                disabled={watchSymbols.length === 0}
                onClick={() =>
                  download("watchlist.txt", watchSymbols.join("\n") + "\n", "text/plain;charset=utf-8")
                }
                className="ml-auto rounded-full border border-[var(--border)] bg-white px-3.5 font-semibold disabled:opacity-40"
              >
                匯出代號清單（.txt）
              </button>
            </div>
            {watch.isPending ? (
              <p className="py-10 text-center text-[var(--dim)]">載入觀察名單中…</p>
            ) : watch.isError ? (
              <div role="alert" className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-6 text-center">
                <p className="font-bold text-[var(--red)]">觀察名單載入失敗</p>
                <p className="mt-2 text-sm text-[var(--dim)]">
                  唔代表名單係空——已儲存嘅收藏未必消失，只係今次讀唔到。
                </p>
                <button type="button" onClick={() => watch.refetch()}
                  className="mt-3 min-h-10 rounded-full bg-[var(--accent)] px-4 font-bold text-white">
                  重新載入觀察名單
                </button>
              </div>
            ) : watchStocks.length === 0 && watchMissing.length === 0 ? (
              <div className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-6 text-center">
                <p className="font-bold">觀察名單是空的</p>
                <p className="mt-2 text-sm text-[var(--dim)]">
                  在「篩選」結果卡右上角按 ☆ 收藏，之後會在這裡顯示。
                </p>
              </div>
            ) : (
              <>
                <div className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5 text-[12.5px] leading-relaxed text-[var(--dim)]"
                  aria-label="觀察名單變化">
                  <b className="text-[var(--text)]">名單變化（加入記錄）</b>
                  {(() => {
                    const entries = watch.data?.entries ?? [];
                    const prevAsOf = meta?.changes.prevAsOf ?? "";
                    const added = entries.filter(
                      (e) => e.addedAt.slice(0, 10) > prevAsOf);
                    return (
                      <>
                        <span>
                          {" "}自上次掃描（{prevAsOf}）後加入 {added.length} 檔
                          {added.length > 0 &&
                            `：${added.map((e) => `${e.symbol}（${e.addedAt.slice(0, 10)}）`).join("、")}`}
                          。
                        </span>
                        <span>
                          移除未有事件記錄（需要 builder migration 加事件表先做到），
                          所以呢度唔會顯示移除，亦唔會估算。
                        </span>
                      </>
                    );
                  })()}
                </div>
                {watchMissing.length > 0 && (
                  <p role="alert" className="rounded-xl bg-[var(--accent-soft)] px-3 py-2 text-[13px] font-semibold text-[var(--accent)]">
                    另有 {watchMissing.length} 檔已收藏但不在目前掃描池，未能顯示：{watchMissing.join("、")}（仍保留喺名單，匯出清單照包）。
                  </p>
                )}
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                  {watchStocks.map(card)}
                </div>
              </>
            )}
          </section>
        )}
      </main>

      <nav aria-label="主要分頁" className="fixed inset-x-0 bottom-0 z-30 border-t border-[var(--border)] bg-white/97 pb-safe backdrop-blur">
        <div className="mx-auto grid max-w-6xl grid-cols-4 px-2">
          {(
            [
              ["overview", "總覽"],
              ["movers", "異動監測"],
              ["screen", `篩選工具${filtered.length !== stats.total ? ` · ${filtered.length}` : ""}`],
              ["watch", `觀察名單${watchSymbols.length ? ` ${watchSymbols.length}` : ""}`],
            ] as [Tab, string][]
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-current={tab === key ? "page" : undefined}
              onClick={() => setTab(key)}
              className={`flex min-h-14 flex-col items-center justify-center gap-0.5 text-[13px] ${
                tab === key ? "font-extrabold text-[var(--accent)]" : "text-[var(--dim)]"
              }`}
            >
              <NavIcon tab={key} active={tab === key} />
              <span>{label}</span>
            </button>
          ))}
        </div>
      </nav>

      {whyStock && (
        <WhyMatchedDrawer
          stock={whyStock}
          conds={conds}
          asOf={meta?.asOf ?? ""}
          onClose={() => setWhyStock(null)}
        />
      )}
      {selected && (
        <Detail
          stock={selected}
          iLedger={meta?.institutional.iShadow}
          iPool={iPool}
          compareStatus={compareStatuses[selected.symbol] ?? "unchecked"}
          onSetCompare={(status) =>
            setCompare.mutate({ symbol: selected.symbol, status })
          }
          comparePending={setCompare.isPending}
          watched={watchSet.has(selected.symbol)}
          onToggle={() =>
            toggleWatch.mutate({
              symbol: selected.symbol,
              watched: !watchSet.has(selected.symbol),
            })
          }
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}

type CompareStatus = "unchecked" | "match" | "mismatch";

function Detail({
  stock: s,
  iLedger,
  iPool,
  compareStatus,
  onSetCompare,
  comparePending,
  watched,
  onToggle,
  onClose,
}: {
  stock: Stock;
  iLedger?: ICounts;
  iPool: ICounts;
  compareStatus: CompareStatus;
  onSetCompare: (status: CompareStatus) => void;
  comparePending: boolean;
  watched: boolean;
  onToggle: () => void;
  onClose: () => void;
}) {
  const dist = pivotDist(s);
  const chg = change20(s);
  const ev = s.canSlim.evidence;
  const cGrowth =
    ev.C && ev.C.prior.val > 0 ? ev.C.current.val / ev.C.prior.val - 1 : null;
  return (
    <Modal label={`${s.symbol} 詳情`} onClose={onClose}
      className="fixed inset-0 z-40">
      <aside className="absolute inset-0 overflow-y-auto bg-[var(--bg)] p-4 pb-safe sm:inset-x-auto sm:right-0 sm:w-[480px] sm:shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-2xl font-extrabold">
              {s.symbol}
              <span className="ml-2 align-middle rounded-full bg-[var(--accent-soft)] px-2.5 py-1 text-[12px] font-bold text-[var(--accent)]">
                {s.rs ? `Muse RS ${s.rs.rating}` : "RS 未排名"}
              </span>
            </h2>
            <p className="mt-0.5 text-[var(--dim)]">{s.name}</p>
            <p className="text-sm text-[var(--faint)]">
              行業：{SECTOR_ZH[s.sector] ?? s.sector} · {s.sector}
            </p>
            <p className="mt-1.5 flex flex-wrap items-center gap-1.5 text-sm text-[var(--faint)]">
              指數成分
              <IndexBadges indices={s.indices} full />
            </p>
          </div>
          <button type="button" aria-label="關閉詳情" onClick={onClose} className="min-w-9 rounded-full border border-[var(--border)] bg-white">
            ✕
          </button>
        </div>

        <div className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <div className="text-[12px] text-[var(--faint)]">收市價（{s.lastBarDate} 快照）</div>
              <div className="text-3xl font-extrabold tabular-nums">
                {fmt(s.close)}{" "}
                <span className={`text-base font-bold ${(s.dayChangePct ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                  日 {signedPct(s.dayChangePct)}
                </span>
              </div>
              <div className="mt-1 text-sm tabular-nums text-[var(--dim)]">
                跳空 {signedPct(s.gapPct)} · 振幅 {s.rangePct !== null ? `${s.rangePct.toFixed(2)}%` : "—"}
              </div>
              <div className="mt-1 text-sm tabular-nums text-[var(--dim)]">
                50 日樞紐 {fmt(pivotOf(s))} · 距樞紐 <b>{pct(dist, 2)}</b>
                <> · 量比50 {s.volumeRatio50 !== null ? `${fmt(s.volumeRatio50)}×` : "—"}</>
              </div>
              {s.rs ? (
                <div className="mt-1 text-sm tabular-nums text-[var(--dim)]">
                  RS 百分位 {fmt(s.rs.percentile, 1)} · 原始分數 {fmt(s.rs.raw, 3)}
                </div>
              ) : (
                <div className="mt-1 text-sm text-[var(--dim)]">
                  {REASON_ZH[s.rsExclusion ?? ""] ?? "未納入 RS 排名"}
                </div>
              )}
            </div>
            <div>
              <Sparkline data={s.spark20} width={220} height={72} large />
              <div className={`mt-1 text-sm font-bold tabular-nums ${(chg ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                最近 20 日 {pct(chg)}
              </div>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              aria-label={watched ? `移除觀察 ${s.symbol}` : `加入觀察 ${s.symbol}`}
              aria-pressed={watched}
              onClick={onToggle}
              className={`rounded-full px-4 font-bold ${
                watched
                  ? "bg-[var(--accent-soft)] text-[var(--accent)] ring-1 ring-[var(--accent)]"
                  : "bg-[var(--accent)] text-white"
              }`}
            >
              {watched ? "★ 已在觀察名單" : "☆ 加入觀察"}
            </button>
            <a
              href={s.finvizUrl}
              target="_blank"
              rel="noreferrer"
              aria-label={`在 Finviz 查看 ${s.symbol}（外部連結）`}
              className="inline-flex min-h-9 items-center rounded-full border border-[var(--accent)] px-4 font-bold text-[var(--accent)]"
            >
              Finviz ↗
            </a>
            
          </div>
          <div className="mt-3 border-t border-[var(--border)] pt-3">
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Finviz 人工比對狀態">
              <span className="text-sm font-semibold">Finviz 人工比對</span>
              {(
                [
                  ["unchecked", "未比對"],
                  ["match", "一致"],
                  ["mismatch", "不一致"],
                ] as [CompareStatus, string][]
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  aria-label={`標記 ${s.symbol} Finviz 比對為${label}`}
                  aria-pressed={compareStatus === key}
                  disabled={comparePending}
                  onClick={() => onSetCompare(key)}
                  className={`rounded-full px-3.5 text-sm font-bold disabled:opacity-50 ${
                    compareStatus === key
                      ? key === "match"
                        ? "bg-[var(--green)] text-white"
                        : key === "mismatch"
                          ? "bg-[var(--red)] text-white"
                          : "bg-[var(--accent)] text-white"
                      : "border border-[var(--border)] bg-white text-[var(--dim)]"
                  }`}
                >
                  {label}
                </button>
              ))}
              
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled
                aria-label="視覺覆核（未啟用）"
                className="cursor-not-allowed rounded-full border border-[var(--border)] bg-[var(--grey-bg)] px-4 font-bold text-[var(--faint)]"
              >
                視覺覆核（未啟用）
              </button>
<InfoButton title="視覺覆核說明"><p>規格 §11：未驗證可呼叫視覺模型，故不提供假覆核入口。Finviz 僅作外部比對；比對狀態存伺服器，跨裝置保留。</p></InfoButton>
            </div>
          </div>
        </div>

        <PatternSection stock={s} />

        <PatternRrSection stock={s} />

        <CandleChartPatternSections stock={s} />

        <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="Minervini 八項">
          <h3 className="font-extrabold">
            Minervini 趨勢模板 <span className="text-[var(--accent)]">{s.minervini.passed}/8</span>
            <span className="ml-2 text-sm font-semibold text-[var(--dim)]">
              {s.minervini.status === "pass" ? "八項全通過" : "未全通過"}
            </span>
          </h3>
          <ul className="mt-2 space-y-1.5 text-sm">
            {MINERVINI_LABELS.map(([key, label]) => (
              <li key={key} className="flex items-center justify-between gap-3">
                <span>{label}</span>
                <StatusChip label={label} display="" status={s.minervini.rules[key] ?? "unknown"} />
              </li>
            ))}
          </ul>
        </section>

        <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="CAN SLIM 七項">
<h3 className="flex flex-wrap items-center gap-2 font-extrabold">
            CAN SLIM 風格 <span className="text-sm font-semibold text-[var(--dim)]">{s.canSlim.label}</span>
            <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">待補 ≠ 不符合</span>
            <InfoButton title="CAN SLIM 說明">
              <p>「待補」代表缺資料或來源未驗證，不等於不符合。</p>
              <p>N：創 252 日新高可判通過；近 30 日 8-K 只係已核實申報事件，非催化證明，未創高者 N 待補催化證據。</p>
              <p>I：I v1（i.public_13f_broadening.v1）已 enforced，結果就係正式 I——comparable cohort 入面 H1≥20 且增減≥max(5, ceil(5% H0))、cohort 解析≥95% 先算通過（2026Q2→Q3 解析 98.13%，ledger 通過 {iLedger?.pass}／未通過 {iLedger?.fail}／未知 {iLedger?.unknown}；現池 {iPool.pass}／{iPool.fail}／{iPool.unknown}）。呢個係公開 13F 贊助廣度，唔係 IBD 機構質素判定；ownership%／top-1 只係 nullable diagnostics，永不做 gate。Form 4 只係內部人活動參考，唔計入 I。</p>
              <p>I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）。「完整通過」要七項全 pass；未知（artifact／無對照）永不迫做 pass/fail。EPS 為 GAAP 攤薄 EPS、單季披露值。</p>
            </InfoButton>
          </h3>
          <ul className="mt-2 space-y-2.5 text-sm">
            {CANSLIM_LABELS.map(([key, label]) => {
              const status = s.canSlim.rules[key] ?? "unknown";
              const reason = s.canSlim.reasons[key];
              return (
                <li key={key}>
                  <div className="flex items-center justify-between gap-3">
                    <span>
                      <b>{key}</b> · {label}
                    </span>
                    <StatusChip label={key} status={status} />
                  </div>
                  {key === "C" && ev.C && (
                    <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                      最新季 EPS {fmt(ev.C.current.val)}（期至 {ev.C.current.end}）vs 去年同季 {fmt(ev.C.prior.val)}
                      {cGrowth !== null && <> · 同比 {pct(cGrowth)}</>}；GAAP 攤薄 EPS，單季披露值
                    </p>
                  )}
                  {key === "A" && ev.A?.annualEps && (
                    <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                      年度 EPS {ev.A.annualEps.map((v) => fmt(v)).join(" → ")}
                      {ev.A.cagr !== null && <> · 三年 CAGR {pct(ev.A.cagr)}</>}
                    </p>
                  )}
                  {key === "S" && (
                    <>
                      <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                        樞紐 {fmt(pivotOf(s))}，距樞紐 {pct(dist, 2)}，量比50{" "}
                        {s.volumeRatio50 !== null ? `${fmt(s.volumeRatio50)}×` : "—"}
                      </p>
                      <ul className="mt-1 space-y-1 text-[12.5px] text-[var(--dim)]" aria-label="S 三種模式">
                        {(
                          [
                            ["base_high", "50 日收市新高代理樞紐", s.sModes.base_high],
                            ["pattern", "形態樞紐突破", s.sModes.pattern],
                            ["recent_breakout", "確認突破 5 日內", s.sModes.recent_breakout],
                          ] as const
                        ).map(([mode, label, m]) => (
                          <li key={mode} className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                            <span className="font-semibold text-[var(--text)]">{label}</span>
                            <StatusChip label={label} display="" status={m.status} />
                            <span>
                              {m.reason
                                ? (REASON_ZH[m.reason] ?? m.reason)
                                : m.status === "pass"
                                  ? "已突破且量比達標"
                                  : "量比未達 1.4× 門檻"}
                              {mode === "recent_breakout" &&
                                s.sModes.recent_breakout.confirmedAgeTradingDays !== null &&
                                ` · 確認後 ${s.sModes.recent_breakout.confirmedAgeTradingDays} 個交易日`}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </>
                  )}
                  {key === "N" && (
                    <p className="mt-0.5 text-[12.5px] leading-relaxed text-[var(--dim)]">
                      {s.catalystProxy.recent8k && s.catalystProxy.latest ? (
                        <>
                          近 {s.catalystProxy.windowDays} 日有 8-K 申報：{s.catalystProxy.latest.filingDate}
                          （{s.catalystProxy.latest.daysAgo} 日前，Items {s.catalystProxy.latest.items}）—
已核實申報事件，非催化證明。
                        </>
                      ) : (
<>近 {s.catalystProxy.windowDays} 日無 8-K 申報。</>
                      )}
                    </p>
                  )}
                  {key === "I" && (
                    <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                      {s.sec13f.status === "ok" ? (
                        <>
                          SEC 13F（primary）：comparable panel manager {fmt(s.sec13f.panelManagersPrev, 0)} →{" "}
                          {fmt(s.sec13f.panelManagersCurr, 0)}（QoQ{" "}
                          <span className={(s.sec13f.panelDelta ?? 0) >= 0 ? "font-bold text-[var(--green)]" : "font-bold text-[var(--red)]"}>
                            {(s.sec13f.panelDelta ?? 0) >= 0 ? "+" : ""}{fmt(s.sec13f.panelDelta, 0)}
                          </span>
                          ，{s.sec13f.periodPrev} → {s.sec13f.periodCurr}）
                        </>
                      ) : s.sec13f.status === "quarantined" ? (
                        <>SEC 13F（primary）：改名／CUSIP 變更 artifact 已 quarantine，QoQ 增減唔顯示</>
                      ) : (
                        <>SEC 13F（primary）：QoQ unknown（Q3 先有記錄）</>
                      )}
                      {" "}· <b className="text-[var(--text)]">I v1 {I_SHADOW_ZH[s.sec13f.iShadow.outcome]}</b>
                      {s.sec13f.iShadow.requiredGain !== null && s.sec13f.iShadow.delta !== null && (
                        <>（增減 {s.sec13f.iShadow.delta >= 0 ? "+" : ""}{fmt(s.sec13f.iShadow.delta, 0)}／需 ≥{fmt(s.sec13f.iShadow.requiredGain, 0)}）</>
                      )}
                      {s.sec13f.iShadow.reason && (
                        <>（{I_SHADOW_REASON_ZH[s.sec13f.iShadow.reason] ?? s.sec13f.iShadow.reason}）</>
                      )}
                      ；正式 I 就係呢個結果（enforced，gate 未過）
                    </p>
                  )}
                  {reason && (
                    <p className="mt-0.5 text-[12.5px] text-[var(--dim)]">
                      {REASON_ZH[reason] ?? reason}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        </section>

        <FundamentalsSection symbol={s.symbol} />
        <HoldersSection symbol={s.symbol} sec13f={s.sec13f} pinned={s.pinned} securityId={s.securityId} />
        <OwnershipSection symbol={s.symbol} />
      </aside>
    </Modal>
  );
}

type Fundamentals = ApiResponse<typeof api, "getFundamentals">;

const CURRENCY_SYMBOL: Record<string, string> = {
  USD: "$", EUR: "€", CNY: "¥", GBP: "£", JPY: "¥", HKD: "HK$",
};
function fmtMoney(v: number | null | undefined, currency = "USD"): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const sym = CURRENCY_SYMBOL[currency] ?? `${currency} `;
  const sign = v < 0 ? "-" : "";
  const abs = Math.abs(v);
  if (abs >= 1e12) return `${sign}${sym}${(abs / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${sign}${sym}${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}${sym}${(abs / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `${sign}${sym}${(abs / 1e3).toFixed(1)}K`;
  return `${sign}${sym}${abs.toFixed(0)}`;
}

const FORM4_CODE_ZH: Record<string, string> = {
  P: "公開市場買入",
  S: "公開市場賣出",
  M: "行使期權",
  F: "預扣稅交股",
  A: "授予",
  G: "贈與",
  C: "轉換",
  X: "行使期權（價內）",
  D: "處置回發行人",
  J: "其他",
  K: "股權互換",
  U: "要約收購處置",
  W: "遺產取得／處置",
};

// SEC EDGAR fundamentals + Form 4 insider proxy, lazy-loaded per stock
// and cached server-side (7d). Form 4 is insider activity only and is
// labelled as a proxy everywhere it appears and never feeds CAN SLIM
// I (official I is the enforced I v1 13F outcome).
function FundamentalsSection({ symbol }: { symbol: string }) {
  const queryClient = useQueryClient();
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ["fundamentals", symbol],
    queryFn: () => api.getFundamentals({ symbol }),
    staleTime: 5 * 60 * 1000,
  });
  const refresh = useMutation({
    mutationFn: () => api.getFundamentals({ symbol, refresh: true }),
    onSuccess: (data) => {
      setRefreshError(null);
      queryClient.setQueryData(["fundamentals", symbol], data);
    },
    onError: (err) =>
      setRefreshError(err instanceof Error ? err.message : "刷新失敗"),
  });
  const d: Fundamentals | undefined = query.data;
  const a = d?.annual ?? null;
  const q = d?.quarter ?? null;
  const b = d?.balance ?? null;
  const ins = d?.insider ?? null;
  const cur = d?.currency ?? "USD";
  const tiles: { label: string; value: string; sub?: string }[] = a
    ? [
        { label: "年度收入", value: fmtMoney(a.revenue, cur), sub: `同比 ${pct(a.revenueYoy)}` },
        { label: "毛利率", value: a.grossMargin !== null ? pct(a.grossMargin) : "—" },
        { label: "營業利潤率", value: a.operatingMargin !== null ? pct(a.operatingMargin) : "—" },
        { label: "淨利率", value: a.netMargin !== null ? pct(a.netMargin) : "—", sub: `淨利 ${fmtMoney(a.netIncome, cur)}` },
        { label: "ROE", value: a.roe !== null ? pct(a.roe) : "—", sub: "年淨利／平均股本" },
        { label: "自由現金流 FCF", value: fmtMoney(a.fcf, cur), sub: `FCF 率 ${a.fcfMargin !== null ? pct(a.fcfMargin) : "—"} · OCF ${fmtMoney(a.ocf, cur)} − 資本開支 ${fmtMoney(a.capex, cur)}` },
        { label: "年度攤薄 EPS", value: a.epsDiluted !== null ? fmt(a.epsDiluted) : "—" },
      ]
    : [];
  if (q) {
    tiles.push(
      { label: "最新季收入", value: fmtMoney(q.revenue, cur), sub: `同比 ${pct(q.revenueYoy)} · 期至 ${q.end}` },
      { label: "最新季攤薄 EPS", value: q.epsDiluted !== null ? fmt(q.epsDiluted) : "—", sub: `同比 ${pct(q.epsYoy)} · 期至 ${q.end}` },
    );
  }
  if (b) {
    tiles.push(
      { label: "流動比率", value: b.currentRatio !== null ? fmt(b.currentRatio) : "—", sub: `資產負債表 ${b.end}` },
      { label: "負債／股本", value: b.debtToEquity !== null ? fmt(b.debtToEquity) : "—", sub: `總負債 ${fmtMoney(b.totalLiabilities, cur)}` },
      { label: "現金及等價物", value: fmtMoney(b.cash, cur), sub: `總資產 ${fmtMoney(b.totalAssets, cur)}` },
    );
  }
  return (
    <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="基本面與內部人交易代理">
      <h3 className="flex flex-wrap items-center gap-2 font-extrabold">
        基本面 <span className="text-sm font-semibold text-[var(--dim)]">SEC EDGAR</span>
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">逐檔懶載入 · 快取 7 日（跟申報／報告節奏）</span>
        <InfoButton title="基本面與 Form 4 代理說明">
          <p>來源：SEC EDGAR companyfacts（us-gaap，外國發行人或用 ifrs-full）同 Form 4 ownership XML，經 EdgarTools thin layer 直連官方 endpoint，唔經 Finviz／Yahoo。金額用公司報表幣別顯示（例如 ASML／CCEP 係 EUR），唔會當美金。開詳情先逐檔取得，存伺服器快取 7 日（跟申報／報告節奏）；撳「刷新基本面」即時重取。頂部刷新掣唔影響呢度。</p>
          <p>期間揀選按長度：年度 = 330–400 日、單季 = 60–120 日，避免 10-Q 單季同年初至今累計混雜。利潤率、FCF、ROE 只喺分子分母同期先計算，唔同期顯示「—」。ROE = 年度淨利 ÷ 平均股本（年末＋上年末）。FCF = 營運現金流 − 資本開支。</p>
          <p>Form 4 只係內部人（高管／董事／10% 股東）交易代理，唔係機構持倉：P = 公開市場買入、S = 公開市場賣出先計入買賣總額；行使期權（M）、預扣稅（F）、授予（A）等分開計，唔當買賣信念。10b5-1 預設計劃交易會標明。</p>
          <p>I（機構支持）：下方機構持股區塊顯示 I v1 enforced 結果（SEC 13F primary），Yahoo holders fallback；I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass），唔用 Form 4 冒充 I。</p>
        </InfoButton>
        <button
          type="button"
          aria-label={`刷新 ${symbol} 基本面`}
          disabled={refresh.isPending || query.isLoading}
          onClick={() => refresh.mutate()}
          className="ml-auto rounded-full border border-[var(--accent)] px-3 text-[13px] font-bold text-[var(--accent)] disabled:opacity-50"
        >
          {refresh.isPending ? "刷新中…" : "↻ 刷新基本面"}
        </button>
      </h3>
      {refreshError && (
        <p className="mt-2 text-sm font-semibold text-[var(--red)]" role="alert">
          刷新失敗：{refreshError}
        </p>
      )}
      {query.isLoading ? (
        <p className="mt-2 text-sm text-[var(--dim)]">向 SEC EDGAR 取得 {symbol} 基本面中…</p>
      ) : query.isError ? (
        <div className="mt-2 text-sm">
          <p className="font-semibold text-[var(--red)]">
            基本面取得失敗：{query.error instanceof Error ? query.error.message : "未知錯誤"}
          </p>
          <button
            type="button"
            aria-label={`重試取得 ${symbol} 基本面`}
            onClick={() => void query.refetch()}
            className="mt-2 rounded-full border border-[var(--accent)] px-3 font-bold text-[var(--accent)]"
          >
            重試
          </button>
        </div>
      ) : d ? (
        <>
          <p className="mt-1 text-[12.5px] tabular-nums text-[var(--dim)]">
            {d.entityName ?? symbol}
            {d.cik !== null && <> · CIK {d.cik}</>}
            {d.currency !== "USD" && <> · 報表幣別 {d.currency}（{d.taxonomy}）</>} · 取得 {fmtRefreshedAt(d.fetchedAt)}
            {d.fromCache ? "（快取）" : "（即時）"}
            {a && <> · 年度期至 {a.end}（{a.form}，申報 {a.filed}）</>}
          </p>
          {d.errors.length > 0 && (
            <ul className="mt-2 space-y-1 text-[13px] font-semibold text-[var(--red)]" role="alert">
              {d.errors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
          {tiles.length > 0 ? (
            <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
              {tiles.map((t) => (
                <div key={t.label} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                  <div className="text-[12px] font-semibold text-[var(--faint)]">{t.label}</div>
                  <div className="text-[17px] font-extrabold tabular-nums">{t.value}</div>
                  {t.sub && <div className="text-[11.5px] tabular-nums text-[var(--dim)]">{t.sub}</div>}
                </div>
              ))}
            </div>
          ) : (
            d.status !== "error" && (
              <p className="mt-2 text-sm text-[var(--dim)]">
                EDGAR 無可用基本面（新上市或披露格式未支援），顯示待補而非估算。
              </p>
            )
          )}

          <div className="mt-4 border-t border-[var(--border)] pt-3">
            <h4 className="flex flex-wrap items-center gap-2 text-[15px] font-extrabold">
              內部人交易代理（Form 4）
              <span className="rounded-full bg-[#b7791f] px-2 py-0.5 text-[11px] font-bold text-white">代理 · 非機構持倉</span>
              <span className="text-[12.5px] font-semibold tabular-nums text-[var(--dim)]">
                近 {ins?.windowDays ?? 180} 日
              </span>
            </h4>
            {!ins ? (
              <p className="mt-1.5 text-sm text-[var(--dim)]">Form 4 資料取得失敗，見上方錯誤。</p>
            ) : ins.filingCount === 0 ? (
              <p className="mt-1.5 text-sm text-[var(--dim)]">
                近 {ins.windowDays} 日無 Form 4 申報（外國發行人內部人一般豁免 Form 4）。無申報唔等於無內部人活動，更唔等於機構支持。
              </p>
            ) : (
              <>
                <p className="mt-1.5 text-sm tabular-nums text-[var(--dim)]">
                  申報 {ins.filingCount} 份（已解析最近 {ins.parsedCount} 份，最新 {ins.latestFilingDate ?? "—"}）·
                  公開市場買入 P：{ins.buys.txns} 筆 / {fmt(ins.buys.shares, 0)} 股 / {fmtMoney(ins.buys.value)} ·
                  賣出 S：{ins.sells.txns} 筆 / {fmt(ins.sells.shares, 0)} 股 / {fmtMoney(ins.sells.value)} ·
                  其他代碼 {ins.otherTxns} 筆（行使／預扣稅／授予等，唔計入買賣）
                </p>
                <ul className="mt-2 space-y-2 text-sm">
                  {ins.recent.map((f) => (
                    <li key={f.accession} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <b>{f.ownerName ?? "（未披露姓名）"}</b>
                        <span className="text-[12.5px] text-[var(--dim)]">
                          {f.officerTitle ||
                            (f.isDirector
                              ? "董事"
                              : f.isTenPercentOwner
                                ? "10% 股東"
                                : f.isOfficer
                                  ? "高管"
                                  : "申報人")}
                        </span>
                        {f.plan10b51 && (
                          <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
                            10b5-1 預設計劃
                          </span>
                        )}
                        <a
                          href={f.url}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={`在 EDGAR 查看 ${f.ownerName ?? symbol} 於 ${f.filingDate} 的 Form 4 申報（外部連結）`}
                          className="ml-auto text-[12.5px] font-bold tabular-nums text-[var(--accent)]"
                        >
                          申報 {f.filingDate} ↗
                        </a>
                      </div>
                      <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                        {f.transactions.length === 0
                          ? f.derivativeCount > 0
                            ? `只有衍生工具交易 ${f.derivativeCount} 筆（期權等），無普通股交易`
                            : "無普通股交易紀錄"
                          : f.transactions
                              .map(
                                (t) =>
                                  `${t.date ?? ""} ${FORM4_CODE_ZH[t.code] ?? `代碼 ${t.code}`} ${t.shares !== null ? `${fmt(t.shares, 0)} 股` : ""}${t.price !== null ? ` @ ${fmt(t.price)}` : ""}`,
                              )
                              .join("；")}
                      </p>
                    </li>
                  ))}
                </ul>
              </>
            )}
            <p className="mt-2.5 rounded-xl bg-[var(--grey-bg)] px-3 py-2 text-[12.5px] leading-relaxed text-[var(--dim)]">
              <b className="text-[var(--text)]">正式 I 機構支持：I v1 enforced（13F）</b> —
              上面 Form 4 只係內部人代理，唔計入 CAN SLIM I；下方機構持股區塊顯示 I v1 enforced 結果（SEC 13F primary），Yahoo holders 只作 fallback。I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）。
            </p>
          </div>
        </>
      ) : null}
    </section>
  );
}

type Holders = ApiResponse<typeof api, "getHolders">;

function heldPct(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? "—"
    : `${(v * 100).toFixed(2)}%`;
}

// Institutional holdings: Python engine market-wide SEC 13F QoQ
// comparable-panel manager count is PRIMARY (embedded per stock,
// descriptive only). Yahoo holders below are FALLBACK/descriptive
// and cache-only in the panel — fetching is scheduler-only in the
// engine, opening a detail never triggers a Yahoo request.
// Official CAN SLIM I is the enforced I v1 13F outcome (operator
// decision 2026-12-22, promotion gate unmet); Yahoo never marks I.
function HoldersSection({ symbol, sec13f, pinned, securityId }: { symbol: string; sec13f: Stock["sec13f"]; pinned: Stock["pinned"]; securityId: string }) {
  const query = useQuery({
    queryKey: ["holders", symbol],
    queryFn: () => api.getHolders({ symbol }),
    staleTime: 5 * 60 * 1000,
  });
  const d: Holders | undefined = query.data;
  const bd = d?.breakdown ?? null;
  const tiles: { label: string; value: string }[] = bd
    ? [
        { label: "機構持股", value: heldPct(bd.institutionsPct) },
        { label: "機構佔流通股", value: heldPct(bd.institutionsFloatPct) },
        { label: "內部人持股", value: heldPct(bd.insidersPct) },
        {
          label: "機構數目",
          value: bd.institutionsCount !== null ? fmt(bd.institutionsCount, 0) : "—",
        },
      ]
    : [];
  return (
    <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="機構持股與主要股東">
      <h3 className="flex flex-wrap items-center gap-2 font-extrabold">
        機構持股 <span className="text-sm font-semibold text-[var(--dim)]">SEC 13F primary · Yahoo fallback</span>
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">季度報告 · 滯後 · 非即時</span>
        <InfoButton title="機構持股說明（13F primary）">
          <p>Primary：SEC 官方 Form 13F bulk data sets（申報窗 2026 年 6–8 月同 9–11 月，報告期 {sec13f.periodPrev} → {sec13f.periodCurr}）。Python 全市場 ingest（全部 CUSIP、7,355,995 行），只計 long 股份、剔除期權；amendments 已處理（restatement 取代、new-holdings 補充）。QoQ 用 comparable panel：兩季都有申報嘅 {fmt(sec13f.panelManagers, 0)} 個 manager 入面，持有呢隻股嘅數目變化，避免新舊申報者進出污染。覆蓋 {sec13f.coverage}/{sec13f.universe}；VYLR Q3 先有記錄所以 QoQ unknown；XOM 改名／CUSIP 變更造成嘅假增減已 quarantine 唔顯示。</p>
          <p>點解只出 manager count、唔出股數總和：13F 股數申報有 outlier（一間 manager 報過 64.5 億股 AAPL），總和唔可信；manager count 唔受影響。I v1 enforced 門檻：H1≥20 且增減≥max(5, ceil(5% H0))，cohort 解析 {sec13f.iShadow.cohortResolutionPct}%（{fmt(sec13f.iShadow.cohortResolved, 0)}/{fmt(sec13f.iShadow.cohortReference, 0)}）≥95%。呢個係公開贊助廣度，唔係買入壓力、唔係機構質素判定；呢個結果就係正式 CAN SLIM I。I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）。Ownership 診斷（集中度／cohort flow／XBRL 分母機構 %／mandate context）喺下方獨立區塊顯示，只係 diagnostics、永不做 gate。</p>
          <p>OKE 注意：CUSIP 已變更，ledger 將佢列為 artifact unknown（正式 I 未知，唔迫判）；pinned broadening 嘅 cross-mapped 增減（−69）照顯示作描述證據，唔會靜靜雞揀一邊。</p>
          <p>Fallback：下方 Yahoo Finance holders 只作描述對照，季度報告、滯後約 45 日，非即時。取得已轉 Python engine scheduler（518 檔排入 7 日週期），UI 唔再觸發任何 Yahoo 請求；呢度只顯示已快取嘅行，無快取就顯示未知，唔會即時去攞、唔會估算。</p>
        </InfoButton>
        <span className="ml-auto rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">Python 全市場 · UI 唔觸發 fetch</span>
      </h3>
      <div className="mt-3">
        <h4 className="flex flex-wrap items-center gap-2 text-[15px] font-extrabold">
          SEC 13F QoQ manager count
          <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-[11px] font-bold text-white">primary · I v1 enforced</span>
          <span className="text-[12.5px] font-semibold tabular-nums text-[var(--dim)]">
            {sec13f.periodPrev} → {sec13f.periodCurr} · 覆蓋 {sec13f.coverage}/{sec13f.universe}
          </span>
        </h4>
        {sec13f.status === "ok" ? (
          <>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div className="rounded-xl bg-[var(--bg)] px-3 py-2">
                <div className="text-[12px] font-semibold text-[var(--faint)]">Panel manager（上季）</div>
                <div className="text-[17px] font-extrabold tabular-nums">{fmt(sec13f.panelManagersPrev, 0)}</div>
              </div>
              <div className="rounded-xl bg-[var(--bg)] px-3 py-2">
                <div className="text-[12px] font-semibold text-[var(--faint)]">Panel manager（今季）</div>
                <div className="text-[17px] font-extrabold tabular-nums">{fmt(sec13f.panelManagersCurr, 0)}</div>
              </div>
              <div className="rounded-xl bg-[var(--bg)] px-3 py-2">
                <div className="text-[12px] font-semibold text-[var(--faint)]">QoQ 增減</div>
                <div className={`text-[17px] font-extrabold tabular-nums ${(sec13f.panelDelta ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                  {(sec13f.panelDelta ?? 0) >= 0 ? "+" : ""}{fmt(sec13f.panelDelta, 0)}
                </div>
              </div>
              <div className="rounded-xl bg-[var(--bg)] px-3 py-2">
                <div className="text-[12px] font-semibold text-[var(--faint)]">全部申報 manager（今季）</div>
                <div className="text-[17px] font-extrabold tabular-nums">{fmt(sec13f.managersCurr, 0)}</div>
              </div>
            </div>
            <p className="mt-1.5 text-[11.5px] tabular-nums text-[var(--dim)]">
              Comparable panel {fmt(sec13f.panelManagers, 0)} 個兩季都有申報嘅 manager · {sec13f.issuer13f}
              {sec13f.titleOfClass ? ` · ${sec13f.titleOfClass}` : ""} · CUSIP {sec13f.cusipCurr}
              {sec13f.cusipChanged ? `（上季 ${sec13f.cusipPrev}，已對照；ledger 列 artifact unknown）` : ""} · 正式 I 見下方 I v1 結果（enforced）
            </p>
          </>
        ) : sec13f.status === "quarantined" ? (
          <p className="mt-1.5 text-sm text-[var(--dim)]">
            改名／CUSIP 變更 artifact 已 quarantine：上季以舊名申報嘅數量唔可比，QoQ 增減唔顯示，唔估算。今季全部申報 manager {fmt(sec13f.managersCurr, 0)}（{sec13f.periodCurr}）。正式 I 未知（artifact，唔迫判 pass/fail）。
          </p>
        ) : (
          <p className="mt-1.5 text-sm text-[var(--dim)]">
            13F QoQ unknown：Q3 先有記錄、Q2 無對應 CUSIP，計唔到增減，維持 unknown，唔估算。正式 I 未知（唔迫判 pass/fail）。
          </p>
        )}
      </div>
      <div className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5">
        <h4 className="flex flex-wrap items-center gap-2 text-[14px] font-extrabold">
          Pinned features（engine release）
          <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">{securityId} · 描述 only</span>
        </h4>
        <p className="mt-1 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
          13F 贊助廣度（comparable-panel manager 增減 &gt; 0）：
          {pinned.broadening.outcome === "unknown" ? (
            <>unknown{pinned.broadening.reason === "possible_corporate_action_artifact" ? "（改名／CUSIP artifact，增減唔顯示）" : "（無 CUSIP/FIGI 對照）"}，唔估算</>
          ) : (
            <>{pinned.broadening.outcome === "pass" ? "擴闊中" : "未擴闊"}（panel {fmt(pinned.broadening.panelPrior, 0)} → {fmt(pinned.broadening.panelCurr, 0)}，增減 {(pinned.broadening.value ?? 0) >= 0 ? "+" : ""}{fmt(pinned.broadening.value, 0)}；panel {fmt(pinned.broadening.panelManagers, 0)} 個 manager，含 amendments／遲報，{pinned.broadening.periodPrev} → {pinned.broadening.periodCurr}）</>
          )}
          。Form 4 內部人買入（90 日）：{pinned.form4.outcome === "unknown" ? "unknown（覆蓋未完整，缺席唔當證據）" : pinned.form4.outcome}。兩者都只係描述證據，唔係正式 I（正式 I 見下面 I v1）。
        </p>
        <p className="mt-1.5 border-t border-[var(--border)] pt-1.5 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
          <b className="text-[var(--text)]">正式 I · I v1 enforced（{sec13f.iShadow.version}）：{I_SHADOW_ZH[sec13f.iShadow.outcome]}</b>
          {sec13f.iShadow.h0 !== null && sec13f.iShadow.h1 !== null ? (
            <>（H0 {fmt(sec13f.iShadow.h0, 0)} → H1 {fmt(sec13f.iShadow.h1, 0)}
            {sec13f.iShadow.delta !== null
              ? <>，增減 {sec13f.iShadow.delta >= 0 ? "+" : ""}{fmt(sec13f.iShadow.delta, 0)}／需 ≥{fmt(sec13f.iShadow.requiredGain, 0)}</>
              : <>，增減唔顯示（artifact）</>}
            ；H1 下限 {sec13f.iShadow.minManagers}，cohort {fmt(sec13f.iShadow.cohortResolved, 0)}/{fmt(sec13f.iShadow.cohortReference, 0)} = {sec13f.iShadow.cohortResolutionPct}%）</>
          ) : (
            <>（無 CUSIP/FIGI 對照，唔估算）</>
          )}
          {sec13f.iShadow.reason && <> · {I_SHADOW_REASON_ZH[sec13f.iShadow.reason] ?? sec13f.iShadow.reason}</>}
          。Ownership 診斷見下方獨立區塊（診斷 only），永不做 gate。I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）。
        </p>
      </div>
      <h4 className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
        Yahoo holders
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">fallback · 描述 only</span>
      </h4>
      {query.isLoading ? (
        <p className="mt-2 text-sm text-[var(--dim)]">讀取 {symbol} 已快取持有人中…</p>
      ) : query.isError ? (
        <div className="mt-2 text-sm">
          <p className="font-semibold text-[var(--red)]">
            持有人取得失敗：{query.error instanceof Error ? query.error.message : "未知錯誤"}
          </p>
          <button
            type="button"
            aria-label={`重試取得 ${symbol} 持有人`}
            onClick={() => void query.refetch()}
            className="mt-2 rounded-full border border-[var(--accent)] px-3 font-bold text-[var(--accent)]"
          >
            重試
          </button>
        </div>
      ) : d ? (
        <>
          <p className="mt-1 text-[12.5px] tabular-nums text-[var(--dim)]">
            {d.reportDate ? (
              <>
                報告日期 {d.reportDate}
                {d.earliestReportDate && <>（名單最早 {d.earliestReportDate}）</>}
                {" "}· 季度申報滯後，非即時持倉
              </>
            ) : (
              <>報告日期 Yahoo 未提供</>
            )}
            {" "}· 取得 {fmtRefreshedAt(d.fetchedAt)}
            （scheduler 快取）
          </p>
          {d.errors.length > 0 && (
            <ul className="mt-2 space-y-1 text-[13px] font-semibold text-[var(--red)]" role="alert">
              {d.errors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
          {d.status === "unknown" ? (
            <p className="mt-2 text-sm text-[var(--dim)]">
              持有人資料未知（待補）：未有 scheduler 產生嘅快取，UI 唔會即時向 Yahoo 攞。未知唔等於無機構持股；上方 13F 先係 primary。
            </p>
          ) : (
            <>
              {tiles.length > 0 && (
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {tiles.map((t) => (
                    <div key={t.label} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                      <div className="text-[12px] font-semibold text-[var(--faint)]">{t.label}</div>
                      <div className="text-[17px] font-extrabold tabular-nums">{t.value}</div>
                    </div>
                  ))}
                </div>
              )}
              {bd && (
                <p className="mt-1.5 text-[11.5px] text-[var(--dim)]">
                  主要股東 breakdown Yahoo 無提供獨立日期；上面報告日期係機構名單嘅季度報告日。
                </p>
              )}
              {d.institutions.length > 0 ? (
                <ul className="mt-3 space-y-2 text-sm">
                  {d.institutions.map((h) => (
                    <li key={h.organization} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <b>{h.organization}</b>
                        <span className="ml-auto text-[15px] font-extrabold tabular-nums">
                          {heldPct(h.pctHeld)}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                        {fmtVolume(h.position)} 股 · {fmtMoney(h.value)}
                        {h.pctChange !== null && (
                          <>
                            {" "}· 較上期{" "}
                            <span className={h.pctChange >= 0 ? "font-bold text-[var(--green)]" : "font-bold text-[var(--red)]"}>
                              {pct(h.pctChange, 2)}
                            </span>
                          </>
                        )}
                        {h.reportDate && <> · 報告 {h.reportDate}</>}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-sm text-[var(--dim)]">
                  Yahoo 無回傳機構名單（只有 breakdown），名單待補。
                </p>
              )}
            </>
          )}
        </>
      ) : null}
    </section>
  );
}

// Ownership diagnostic (ownership_profile.v2): engine-computed
// evidence blocks embedded server-side, lazy per symbol. Diagnostic
// only — never gates CAN SLIM I (official I is the enforced I v1
// outcome in the 機構持股 section above). No composite score.
// Mandate context is mandate_unknown pool-wide (no coverage-mapped
// N-PORT evidence yet); the broad-book badge is a factual signature
// and is never labelled passive. 13F (manager lens) and N-PORT
// (fund-series lens) overlap and are non-additive — never summed.
type Ownership = ApiResponse<typeof api, "getOwnership">;

const OWNERSHIP_REASON_ZH: Record<string, string> = {
  no_cusip_figi_mapping: "無 CUSIP/FIGI 對照，計唔到 ownership 診斷，維持 unknown，唔估算",
  no_shares_outstanding_within_7d_before_period:
    "報告期前 7 日內無 XBRL 股本 fact，分母未知，唔用舊數冒充",
  no_xbrl_shares_outstanding_facts: "無 XBRL 股本 fact，分母未知",
  no_shares_outstanding_within_30d_before_period:
    "報告期前 30 日內無 XBRL 股本 fact，嚴格同 approx 分母都未知，唔用舊數冒充",
  multi_class_issuer_denominator_not_class_specific:
    "多類別股份發行人，分母唔係類別專屬，唔計機構 %",
  no_form4_transactions_in_90d_window_or_coverage_incomplete:
    "90 日窗口內無 Form 4 交易或覆蓋未完整，insider 狀態 unknown（唔等於無買賣）",
  group_row_not_extracted_ambiguity_typed_unknown:
    "DEF 14A group 行抽取有歧義，維持 unknown，唔估算",
  not_in_def14a_pilot_or_no_proxy: "無 DEF 14A proxy 或未嘗試解析，unknown（full-universe disposition）",
  no_13dg_found_in_subject_feed: "subject-company feed 無搵到 SC 13D/G 申報（唔等於無 5%+ 持有人）",
};
const QUALITY_REASON_ZH: Record<string, string> = {
  count_vs_shareflow_direction_disagreement: "人數方向同股數流方向不一致",
  reported_shares_over_102pct_of_strict_denominator:
    "申報股數超過嚴格分母 102%",
  no_prior_period_changes: "無上季 cohort flow 可比",
};
const OWNERSHIP_FLAG_ZH: Record<string, string> = {
  denominator_preceding_within_7d_approximate: "分母係報告期前 7 日內嘅近似值",
  reported_shares_over_100pct_of_outstanding:
    "申報股數超過股本 100%（申報滯後／重疊等效應，已標記、唔 clamp）",
  multiple_cusips_same_period_summed: "同期多個 CUSIP 合併計算",
  denominator_approx_preceding_8_30d:
    "分母係報告期前 8–30 日嘅 approx 值（同嚴格 % 分開標示）",
};
const MANDATE_BUCKET_ZH: [string, string][] = [
  ["known_passive", "已知被動 known_passive"],
  ["known_active", "已知主動 known_active"],
  ["known_mixed", "混合 known_mixed"],
  ["mandate_unknown", "未知 mandate_unknown"],
];

function ownPct(v: number | null | undefined, digits = 1): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? "—"
    : `${(v * 100).toFixed(digits)}%`;
}
function fmtSignedShares(v: number): string {
  const sign = v > 0 ? "+" : v < 0 ? "−" : "";
  return `${sign}${fmtVolume(Math.abs(v))}`;
}

// I challenger shadow + audit: dated pair results inside the
// expandable 13F detail only. Candidate verdicts are shadow/audit
// only — no screener row badge, preset condition, CSV/export field
// or live CAN SLIM count effect. Official I remains the enforced
// I v1 outcome (ledger counts from meta.institutional.iShadow),
// unchanged by this block.
type Challenger = Ownership["challenger"];
const CHALLENGER_OUTCOME_ZH: Record<string, string> = {
  pass: "通過 pass",
  fail: "未通過 fail",
  unknown: "未知 unknown",
};
const CHALLENGER_REASON_ZH: Record<string, string> = {
  broadening_in_one_pair_only: "只係其中一個 pair 達 broadening，另一個未達",
  broadening_in_neither_pair: "兩個 pair 都未達 broadening",
  prior_gain_not_positive: "prior pair gain ≤ 0（唔係正數）",
  latest_broadening_not_met: "latest pair 未達全 broadening hurdle",
  latest_broadening_and_prior_gain_not_met:
    "latest pair 未達 broadening，且 prior gain ≤ 0",
  cusip_not_in_aggregate: "CUSIP 唔喺 13F aggregate 入面，pair 計唔到",
  multiple_cusips_not_unioned: "多個 CUSIP 未 union，pair 計唔到",
  no_cusip_mapping: "無 CUSIP 對照，pair 計唔到",
  not_in_shadow_universe: "唔喺 shadow universe（新入池／無對照）",
};
function challengerOutcomeChip(outcome: string) {
  const cls =
    outcome === "pass"
      ? "bg-[var(--green-bg)] text-[var(--green)]"
      : "bg-[var(--grey-bg)] text-[var(--dim)]";
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${cls}`}>
      {CHALLENGER_OUTCOME_ZH[outcome] ?? outcome}
    </span>
  );
}
function fmtSignedCount(v: number): string {
  return v > 0 ? `+${fmt(v, 0)}` : v < 0 ? `−${fmt(Math.abs(v), 0)}` : "0";
}

function ChallengerShadowBlock({ challenger }: { challenger: Challenger }) {
  const { meta, row } = challenger;
  const pairLabels = ["Prior pair（前一季對）", "Latest pair（最新季對）"];
  return (
    <details className="mt-4 rounded-xl bg-[var(--surface-low)] px-3 py-2.5">
      <summary className="cursor-pointer text-[12.5px] font-bold text-[var(--dim)]">
        I challenger shadow audit（shadow only · 唔計入 I · 展開睇兩季 pair 結果）
      </summary>
      <div className="mt-2">
        <p className="text-[12.5px] leading-relaxed text-[var(--dim)]">
          Challenger（{meta.candidateId}）：latest pair 照舊全 v1 broadening
          （H1≥20 且 gain≥max(5, ceil(5% H0))），prior pair 只要求 gain&gt;0。
          Frozen v2（{meta.frozenV2CandidateId}）：兩個 pair 都要全 broadening。
          正式 I 係 enforced I v1，唔變（ledger 通過 {meta.v1Ledger.pass}／未通過{" "}
          {meta.v1Ledger.fail}／未知 {meta.v1Ledger.unknown}）；下面 candidate
          verdict 只係 shadow/audit，唔入 screener row badge、preset、CSV/export，
          亦唔改 live CAN SLIM count。
        </p>

        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div className="rounded-xl bg-white px-3 py-2">
            <div className="text-[12px] font-semibold text-[var(--faint)]">正式 I v1（enforced）</div>
            <div className="mt-1">{challengerOutcomeChip(row.v1)}</div>
          </div>
          <div className="rounded-xl bg-white px-3 py-2">
            <div className="text-[12px] font-semibold text-[var(--faint)]">Frozen v2（shadow）</div>
            <div className="mt-1">{challengerOutcomeChip(row.frozenV2)}</div>
            {row.frozenV2Reason && (
              <div className="mt-1 text-[11.5px] leading-relaxed text-[var(--dim)]">
                {CHALLENGER_REASON_ZH[row.frozenV2Reason] ?? row.frozenV2Reason}
              </div>
            )}
          </div>
          <div className="rounded-xl bg-white px-3 py-2">
            <div className="text-[12px] font-semibold text-[var(--faint)]">Challenger（shadow）</div>
            <div className="mt-1">{challengerOutcomeChip(row.challenger)}</div>
            {row.challengerReason && (
              <div className="mt-1 text-[11.5px] leading-relaxed text-[var(--dim)]">
                {CHALLENGER_REASON_ZH[row.challengerReason] ?? row.challengerReason}
              </div>
            )}
          </div>
        </div>

        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
          {row.pairs.map((pair, i) => (
            <div key={`${pair.from}-${pair.to}`} className="rounded-xl bg-white px-3 py-2">
              <div className="text-[12px] font-semibold text-[var(--faint)]">
                {pairLabels[i]} · {pair.from} → {pair.to}
              </div>
              {pair.holdersFrom !== null && pair.holdersTo !== null && pair.gain !== null && pair.requiredGain !== null ? (
                <>
                  <div className="mt-1 text-[15px] font-extrabold tabular-nums">
                    持有人 {fmt(pair.holdersFrom, 0)} → {fmt(pair.holdersTo, 0)}
                    <span className="ml-2 text-[13px] font-bold text-[var(--dim)]">
                      gain {fmtSignedCount(pair.gain)} vs required +{fmt(pair.requiredGain, 0)}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                    Broadening {pair.broadening ? "達成" : "未達"}
                    {i === 0 && row.priorGainSign && (
                      <>
                        {" "}· prior gain 符號：
                        {row.priorGainSign === "positive"
                          ? "正數（>0，challenger prior 條件達成）"
                          : row.priorGainSign === "negative"
                            ? "負數（≤0，challenger prior 條件未達）"
                            : "零（≤0，challenger prior 條件未達）"}
                      </>
                    )}
                    {pair.panelManagers !== null && <> · panel {fmt(pair.panelManagers, 0)} 個 manager</>}
                  </p>
                </>
              ) : (
                <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--dim)]">
                  Pair 持有人數 unknown：
                  {CHALLENGER_REASON_ZH[row.reason ?? ""] ?? row.reason ?? "無對照"}，
                  唔估算、唔迫判 pass/fail。
                </p>
              )}
            </div>
          ))}
        </div>

        <h5 className="mt-3 text-[13px] font-extrabold">
          Capped sensitivity grid{" "}
          <span className="text-[12px] font-semibold text-[var(--dim)]">
            diagnostic-only · preregistered · 唔准揀最好睇嗰個 cap promote（no cherry-pick）
          </span>
        </h5>
        <div className="mt-1.5 grid grid-cols-5 gap-1.5">
          {row.capped.map((c) => {
            const pool = meta.sensitivityGrid.find((g) => g.capPct === c.capPct);
            return (
              <div key={c.capPct} className="rounded-xl bg-white px-2 py-2 text-center">
                <div className="text-[12px] font-semibold text-[var(--faint)]">cap {c.capPct}%</div>
                <div className="mt-1">{challengerOutcomeChip(c.outcome)}</div>
                <div className="mt-1 text-[11px] tabular-nums text-[var(--dim)]">
                  全池 pass {pool ? pool.pass : "—"}
                </div>
              </div>
            );
          })}
        </div>
        <p className="mt-1.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
          Cap 係 prior pair gain hurdle 上限（0% 即 challenger 本身）；全池 pass{" "}
          {meta.sensitivityGrid.map((g) => g.pass).join("/")}，隨 cap 上升單調下降
          {meta.sensitivityMonotonicPass ? "（monotonic ✓）" : ""}，只作診斷，唔係 promotion 候選。
        </p>

        <p className="mt-2 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
          全池（latest slice）：challenger 通過 {meta.challengerLedger.pass}／未通過{" "}
          {meta.challengerLedger.fail}／未知 {meta.challengerLedger.unknown}；frozen v2 通過{" "}
          {meta.frozenV2Ledger.pass}／未通過 {meta.frozenV2Ledger.fail}／未知{" "}
          {meta.frozenV2Ledger.unknown}。Audit：one-pair broadening fail 共{" "}
          {meta.audit.onePairTotal} 檔（{meta.audit.priorPassLatestFail} 檔 prior pass／latest
          fail，贊助退潮；{meta.audit.latestPassPriorFail} 檔 latest pass／prior fail，新
          inflection）；v1 pass → v2 fail {meta.audit.v1PassV2FailTotal} 檔（
          {meta.audit.v1PassV2FailPriorNegative} 檔 prior gain 負數、真 reversal；
          {meta.audit.v1PassV2FailPriorPositive} 檔正數但未到 hurdle；challenger admit{" "}
          {meta.audit.challengerAdmits} 檔、reject {meta.audit.challengerRejects} 檔）。
        </p>
        <p className="mt-1.5 text-[11.5px] leading-relaxed text-[var(--dim)]">
          PIT limit：single aggregate cutoff {meta.cutoffAt}，唔係 PIT evaluation
          pairs，motivating slice 只係 development evidence，唔可以用嚟 tune。
          Panel 係 universe-scoped（兩期都有持有 universe CUSIP 嘅 manager），同 v1
          market-wide comparable panel 唔同。Unknown 永不迫判 pass/fail。Run {meta.runId}；
          shadow only，未 enforced、promotion gate 未過、scheduled candidates{" "}
          {meta.scheduledCandidates}。
        </p>
      </div>
    </details>
  );
}

function OwnershipSection({ symbol }: { symbol: string }) {
  const query = useQuery({
    queryKey: ["ownership", symbol],
    queryFn: () => api.getOwnership({ symbol }),
    staleTime: 5 * 60 * 1000,
  });
  const d: Ownership | undefined = query.data;
  const p = d?.profile;
  const meta = d?.meta;
  const tile = (label: string, value: string, sub?: string) => (
    <div key={label} className="rounded-xl bg-[var(--bg)] px-3 py-2">
      <div className="text-[12px] font-semibold text-[var(--faint)]">{label}</div>
      <div className="text-[17px] font-extrabold tabular-nums">{value}</div>
      {sub && <div className="text-[11.5px] tabular-nums text-[var(--dim)]">{sub}</div>}
    </div>
  );
  return (
    <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="Ownership 機構持股診斷">
      <h3 className="flex flex-wrap items-center gap-2 font-extrabold">
        Ownership 機構持股診斷
        <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-bold text-[var(--accent)]">診斷 only · 唔計入 I</span>
        <InfoButton title="Ownership 診斷說明（診斷 only）">
          <p>呢個區塊係獨立證據 blocks，唔係 composite score，亦唔影響 CAN SLIM I——正式 I 係上面機構持股區塊嘅 I v1 enforced 結果，呢度任何數字都唔會改 I。</p>
          <p>集中度：Top1/5/10 係佔「已申報 13F common-long 股數」嘅比例，唔係佔股本；HHI 係各 holder 佔申報股數比例嘅平方和，有效持有人數 = 1/HHI（等權換算）。Top-10 名單嘅 manager 名嚟自 13F bulk ZIP 嘅 COVERPAGE。</p>
          <p>QoQ cohort flow：用兩季都有申報嘅 comparable panel（{meta ? fmt(meta.comparablePanelManagers, 0) : "—"} 個 manager），分新入／加倉／減倉／清倉／不變（±5% deadband 內算不變）。係申報持倉變化，唔係交易記錄。Quality finding v2 只標 material conflict（全池 {meta?.counts.conflict ?? "—"} 檔）：人數方向同股數流方向不一致、或申報股數超過嚴格分母 102% 先算；舊 conflict flag（雙邊各 ≥35% active changers，全池 {meta?.counts.conflictLegacy ?? "—"} 檔，判別力低）保留作對照。門檻係 starting thresholds，blinded precision/recall audit 未跑。</p>
          <p>4 季 trend：最近四個季末 13F 持有人數同 directionScore（每季升 +1／跌 −1 合計），只係方向診斷，唔取代 enforced 兩季 I v1。</p>
          <p>機構持股 %：申報 13F 股數 ÷ XBRL 股本（shares outstanding）。嚴格版分母只接受報告期當日或之前 7 日內嘅 fact（全池 {meta?.counts.institutionalPctKnown ?? "—"} 檔）；另有分開標示嘅 approx 版用報告期前 8–30 日 fact（+{meta?.counts.denominatorApprox8_30d ?? "—"} 檔），唔會取代嚴格版。兩者都無就 unknown，nearest fact 只作 provenance 顯示、唔會攞嚟做分母。超過 100% 會標記、唔 clamp。</p>
          <p>Mandate context：要 coverage-mapped N-PORT 證據（覆蓋 ≥80%、180 日內新鮮、0.9/0.1 門檻）先分 known_passive／known_active／known_mixed。R1 series→manager crosswalk 已跑：{meta ? fmt(meta.mandateCrosswalk.registrants, 0) : "—"} 個 registrant 入面 exact_name {meta?.mandateCrosswalk.exactName ?? "—"}、holdings_containment_candidate {meta?.mandateCrosswalk.holdingsContainmentCandidate ?? "—"}、unmapped {meta ? fmt(meta.mandateCrosswalk.unmapped, 0) : "—"}，mandate evidence 生成 {meta?.mandateCrosswalk.evidenceGenerated ?? "—"}（無 exact match 過 index-share + coverage 門檻），所以全池仍然 mandate_unknown，唔扮有分類。Broad-book badge（申報簿 &gt;1,500 隻 CUSIP）只係事實簽名，永遠唔等於 passive；narrow-book（≤250 隻）亦唔等於 active。</p>
          <p>Fund lens（N-PORT）：基金 series 申報持倉，bucket 只分 index_tracking（series 名明確寫 index）同 unclassified（未分類，唔等於 active）。同 13F 重疊、唔可以相加。</p>
          <p>Insider（Form 4）：open-market 購買（RSU／option code 剔除），cluster30d 計 30 日內唔同 officer/director 買入；cluster signal（≥3 人）係 shadow only，唔入任何 gate，同 13F 亦唔可以相加。</p>
          <p>DEF 14A（full universe）：directors+officers group beneficial ownership（包 60 日內可取得權利），全池 disposition parsed {meta?.def14aDispositions.parsed ?? "—"}／unknown {meta?.def14aDispositions.unknown ?? "—"}／no_proxy_found {meta?.def14aDispositions.noProxyFound ?? "—"}（ownership 已知 514 檔入面 parsed {meta?.counts.def14aParsed ?? "—"} 檔）；unknown 連原因，唔估算。Group extraction 係 best-effort，數字要同 proxy 原文核對先好用；抽到接近股本（&gt;90% 股本又無申報 %）或 group % &gt;50 嘅會標疑似抽錯行、唔當 group 持股顯示；parsed 計數包括呢啲疑似行。</p>
          <p>SC 13D/G（5%+ lens）：subject-company EDGAR feed 最新申報，percent-of-class 同 reporting person 解析到先顯示，解析唔到就 unknown（全池 known {meta?.counts.schedule13dgKnown ?? "—"} 檔、percent 解析 {meta?.counts.schedule13dgPctParsed ?? "—"} 檔）。呢個係獨立 5%+ beneficial ownership lens，同 13F 重疊、永遠唔可以相加，亦唔入 I。</p>
          <p>Double-count guard：13F 係 manager lens、N-PORT 係 fund-series lens，同一批股份可以同時出現喺兩邊，兩個 lens 重疊、唔可以相加。Mandate buckets 股數要同申報總股數對賬。</p>
          <p>來源：Python engine ownership_profile.v2（run {meta?.runId ?? "—"}），SEC 13F 報告期 {meta?.priorPeriodOfReport ?? "—"} → {meta?.periodOfReport ?? "—"}，cutoff {meta?.cutoffAt.slice(0, 10) ?? "—"}；全池 {meta?.counts.computed ?? "—"}/{meta?.universeCount ?? "—"} 計到，{meta?.counts.unknownNoCusip ?? "—"} 檔無 CUSIP 對照 unknown。季度申報滯後約 45 日，非即時持倉。</p>
        </InfoButton>
        {meta && (
          <span className="ml-auto text-[12.5px] font-semibold tabular-nums text-[var(--dim)]">
            13F {meta.priorPeriodOfReport} → {meta.periodOfReport}
          </span>
        )}
      </h3>
      {query.isLoading ? (
        <p className="mt-2 text-sm text-[var(--dim)]">讀取 {symbol} ownership 診斷中…</p>
      ) : query.isError ? (
        <div className="mt-2 text-sm">
          <p className="font-semibold text-[var(--red)]">
            Ownership 診斷取得失敗：{query.error instanceof Error ? query.error.message : "未知錯誤"}
          </p>
          <button
            type="button"
            aria-label={`重試取得 ${symbol} ownership 診斷`}
            onClick={() => void query.refetch()}
            className="mt-2 rounded-full border border-[var(--accent)] px-3 font-bold text-[var(--accent)]"
          >
            重試
          </button>
        </div>
      ) : p && meta ? (
        p.status === "unknown" || !p.concentration || !p.changes || !p.mandate ? (
          <p className="mt-2 text-sm text-[var(--dim)]">
            Ownership 診斷 unknown：{OWNERSHIP_REASON_ZH[p.reason ?? ""] ?? p.reason ?? "無對照"}。
            未知唔等於無機構持股；正式 I 見上面機構持股區塊。
          </p>
        ) : (
          <>
            {p.flags.length > 0 && (
              <ul className="mt-2 space-y-1">
                {p.flags.map((f) => (
                  <li key={f} className="inline-block rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11.5px] font-bold text-[var(--dim)] mr-1.5">
                    {OWNERSHIP_FLAG_ZH[f] ?? f}
                  </li>
                ))}
              </ul>
            )}

            <h4 className="mt-3 text-[15px] font-extrabold">集中度 Concentration</h4>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
              {tile("持有人數 holderCount", fmt(p.concentration.holderCount, 0), `申報股數 ${fmtVolume(p.concentration.totalReportedShares)} 股`)}
              {tile("Top 1 佔申報", ownPct(p.concentration.top1PctReported))}
              {tile("Top 5 佔申報", ownPct(p.concentration.top5PctReported))}
              {tile("Top 10 佔申報", ownPct(p.concentration.top10PctReported))}
              {tile("HHI", p.concentration.hhi.toFixed(4))}
              {tile("有效持有人數", fmt(p.concentration.effectiveHolders, 1), "1/HHI 等權換算")}
            </div>
            <p className="mt-1.5 text-[11.5px] text-[var(--dim)]">
              比例分母係已申報 13F common-long 股數，唔係股本。CUSIP {p.cusips.join("、") || "—"}
              {p.institutionalPctApprox !== null && "。Top holders 佔股本用 approx（8–30 日）分母。"}
            </p>
            <ul className="mt-2 space-y-2 text-sm">
              {p.concentration.topHolders.map((h, i) => (
                <li key={h.managerCik} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="font-bold tabular-nums text-[var(--faint)]">{i + 1}</span>
                    <b className="min-w-0">{h.name}</b>
                    {h.broadBookBadge && (
                      <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">闊簿 broad book · 非 passive 標籤</span>
                    )}
                    <span className="ml-auto text-[15px] font-extrabold tabular-nums">{ownPct(h.pctReported, 2)}</span>
                  </div>
                  <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                    {fmtVolume(h.shares)} 股 · 佔申報 {ownPct(h.pctReported, 2)} · 佔股本 {h.pctOutstanding !== null ? ownPct(h.pctOutstanding, 2) : "未知（無分母）"}
                  </p>
                </li>
              ))}
            </ul>

            {p.trend4q && (
              <>
                <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
                  4 季持有人 trend <span className="text-[12.5px] font-semibold text-[var(--dim)]">13F holder count · 診斷 only，唔取代 I v1</span>
                </h4>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {p.trend4q.holderCounts.map((c, i) => (
                    <div key={meta.trendPeriods[i] ?? i} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                      <div className="text-[12px] font-semibold text-[var(--faint)]">{meta.trendPeriods[i] ?? `Q${i + 1}`}</div>
                      <div className="text-[17px] font-extrabold tabular-nums">{fmt(c, 0)}</div>
                      {i > 0 && (
                        <div className="text-[11.5px] tabular-nums text-[var(--dim)]">
                          {(p.trend4q?.steps[i - 1] ?? 0) > 0 ? "▲ 升" : (p.trend4q?.steps[i - 1] ?? 0) < 0 ? "▼ 跌" : "— 平"}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
                <p className="mt-1.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                  directionScore <b className="text-[var(--text)]">{p.trend4q.directionScore > 0 ? `+${p.trend4q.directionScore}` : p.trend4q.directionScore}</b>
                  （每季升 +1／跌 −1）· 淨變化 {p.trend4q.netChange > 0 ? "+" : ""}{fmt(p.trend4q.netChange, 0)}{p.trend4q.netChangePct !== null ? `（${p.trend4q.netChangePct > 0 ? "+" : ""}${ownPct(p.trend4q.netChangePct)}）` : "（起始季為 0，% 不適用）"}
                </p>
              </>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
              QoQ cohort flow <span className="text-[12.5px] font-semibold text-[var(--dim)]">comparable panel · 申報變化非交易</span>
            </h4>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
              {tile("新入 new", fmt(p.changes.new, 0), `${fmtSignedShares(p.changes.newShares)} 股`)}
              {tile("加倉 adding", fmt(p.changes.adding, 0), `${fmtSignedShares(p.changes.addDeltaShares)} 股`)}
              {tile("減倉 trimming", fmt(p.changes.trimming, 0), `${fmtSignedShares(p.changes.trimDeltaShares)} 股`)}
              {tile("清倉 exit", fmt(p.changes.exit, 0), `−${fmtVolume(p.changes.exitShares)} 股`)}
              {tile("不變 unchanged", fmt(p.changes.unchanged, 0), `±${p.changes.deadbandPct}% deadband 內`)}
              {tile("淨變化 net", fmtSignedShares(p.changes.netDeltaShares), `panel 持有人 ${fmt(p.changes.panelHoldersPrior, 0)} → ${fmt(p.changes.panelHoldersCurrent, 0)}`)}
            </div>
            {p.qualityFinding?.materialConflict ? (
              <p className="mt-2 rounded-xl bg-[var(--accent-soft)] px-3 py-2 text-[12.5px] leading-relaxed tabular-nums text-[var(--accent-dark)]">
                <b>Material conflict（quality v2）</b>：
                {p.qualityFinding.reasons.map((r) => QUALITY_REASON_ZH[r] ?? r).join("；")}。
                加倉方 {fmt(p.changes.conflictEvidence.upManagers, 0)} 個 vs 減倉方 {fmt(p.changes.conflictEvidence.downManagers, 0)} 個
                （active changers {fmt(p.changes.conflictEvidence.activeChangers, 0)}，較細一邊流量佔申報 {ownPct(p.qualityFinding.minSideFlowPctReported ?? 0, 2)}）。
                唔當單邊訊號讀；舊 conflict flag {p.qualityFinding.legacyConflictFlag ? "同時觸發" : "未觸發"}（保留對照）。
              </p>
            ) : (
              <p className="mt-2 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
                無 material conflict（quality v2，全池 {meta.counts.conflict} 檔觸發）：加倉方 {fmt(p.changes.conflictEvidence.upManagers, 0)} 個 vs 減倉方 {fmt(p.changes.conflictEvidence.downManagers, 0)} 個
                （較細一邊佔 active changers {ownPct(p.changes.conflictEvidence.minSideShare)}、流量佔申報 {ownPct(p.qualityFinding?.minSideFlowPctReported ?? 0, 2)}）。
                舊 conflict flag {p.changes.conflictFlag ? "有觸發" : "未觸發"}（全池 {meta.counts.conflictLegacy} 檔，判別力低，保留對照唔做主訊號）。
              </p>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">機構持股 %（XBRL 股本分母）</h4>
            {p.institutionalPct !== null && p.denominator?.status === "known" ? (
              <>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {tile("機構持股 %", ownPct(p.institutionalPct), "申報股數 ÷ 股本")}
                  {tile("股本 shares outstanding", fmtVolume(p.denominator.sharesOutstanding), p.denominator.approximate ? "近似（報告期前 7 日內）" : "報告期當日")}
                </div>
                <p className="mt-1.5 text-[11.5px] leading-relaxed tabular-nums text-[var(--dim)]">
                  分母 provenance：{p.denominator.taxonomy}:{p.denominator.concept} · periodEnd {p.denominator.periodEnd}
                  {p.denominator.form ? ` · ${p.denominator.form}` : ""}
                  {p.denominator.filedAt ? ` · filed ${p.denominator.filedAt}` : ""}
                  {p.denominator.accession ? ` · accession ${p.denominator.accession}` : ""}
                  {p.denominator.approximate ? " · approximate（非報告期當日）" : ""}
                  。超過 100% 會標記、唔 clamp。
                </p>
              </>
            ) : p.institutionalPctApprox !== null && p.denominator?.status === "known" ? (
              <>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {tile("機構持股 %（approx 8–30 日）", ownPct(p.institutionalPctApprox), "嚴格版 unknown，呢個係分開標示嘅近似值")}
                  {tile("股本 shares outstanding（approx）", fmtVolume(p.denominator.sharesOutstanding), `報告期前 ${p.denominator.ageDays ?? "—"} 日`)}
                </div>
                <p className="mt-1.5 text-[11.5px] leading-relaxed tabular-nums text-[var(--dim)]">
                  Approx 分母 provenance：{p.denominator.taxonomy}:{p.denominator.concept} · periodEnd {p.denominator.periodEnd}
                  {p.denominator.form ? ` · ${p.denominator.form}` : ""}
                  {p.denominator.filedAt ? ` · filed ${p.denominator.filedAt}` : ""}
                  {p.denominator.accession ? ` · accession ${p.denominator.accession}` : ""}
                  。嚴格（≤7 日）機構 % 維持 unknown，approx 唔取代嚴格版；超過 100% 會標記、唔 clamp。
                </p>
              </>
            ) : (
              <p className="mt-2 text-sm leading-relaxed text-[var(--dim)]">
                機構持股 % unknown：{OWNERSHIP_REASON_ZH[p.denominator?.reason ?? ""] ?? p.denominator?.reason ?? "分母未知"}，唔估算。
                {p.denominator?.nearestFact && (
                  <>
                    {" "}最近 fact（只作 provenance，唔做分母）：{p.denominator.nearestFact.taxonomy}:{p.denominator.nearestFact.concept}
                    {" "}{fmtVolume(p.denominator.nearestFact.val)} 股 · periodEnd {p.denominator.nearestFact.periodEnd} · filed {p.denominator.nearestFact.filedAt}。
                  </>
                )}
              </p>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
              Mandate context <span className="text-[12.5px] font-semibold text-[var(--dim)]">coverage-mapped N-PORT 證據未有</span>
            </h4>
            <ul className="mt-2 space-y-1.5">
              {MANDATE_BUCKET_ZH.map(([key, label]) => {
                const b = p.mandate?.buckets[key] ?? { managers: 0, shares: 0, pctReported: 0 };
                return (
                  <li key={key} className="flex items-center gap-2 text-[12.5px] tabular-nums">
                    <span className="w-[168px] shrink-0 font-semibold">{label}</span>
                    <span className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--grey-bg)]">
                      <span className="block h-full rounded-full bg-[var(--accent-container)]" style={{ width: `${Math.min(100, b.pctReported * 100)}%` }} />
                    </span>
                    <b className="w-14 text-right">{ownPct(b.pctReported)}</b>
                    <span className="w-16 text-right text-[var(--dim)]">{fmt(b.managers, 0)} mgr</span>
                  </li>
                );
              })}
            </ul>
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-[var(--dim)]">
              未有 coverage-mapped N-PORT mandate 證據（全池 {fmt(meta.nportEvidenceManagers, 0)} 個 manager 有證據；R1 crosswalk exact_name {meta.mandateCrosswalk.exactName}／containment candidate {meta.mandateCrosswalk.holdingsContainmentCandidate}／unmapped {fmt(meta.mandateCrosswalk.unmapped, 0)}，evidence 生成 {meta.mandateCrosswalk.evidenceGenerated}），所以全部 mandate_unknown——唔係話全部係 active，亦唔係全部 passive，係未分類，唔會用 candidate 扮 label。
            </p>
            <p className="mt-1.5 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
              闊簿 broad-book badge：{fmt(p.mandate.broadBookBadge.managers, 0)} 個 manager · {fmtVolume(p.mandate.broadBookBadge.shares)} 股 · 佔申報 {ownPct(p.mandate.broadBookBadge.pctReported)}
              （規則：{p.mandate.broadBookBadge.rule}）——事實簽名，永遠唔等於 passive。
              窄簿 narrow-book：{fmt(p.mandate.narrowBookSignature.managers, 0)} 個 · 佔申報 {ownPct(p.mandate.narrowBookSignature.pctReported)}，亦唔等於 active。
            </p>
            <p className="mt-1.5 text-[11.5px] leading-relaxed text-[var(--dim)]">
              Double-count guard：13F（manager lens）同 N-PORT（fund-series lens）重疊、唔可以相加；
              buckets 股數 {fmtVolume(p.mandate.doubleCountGuard.bucketShares)} {p.mandate.doubleCountGuard.reconciles ? "=" : "≠"} 申報總股數 {fmtVolume(p.mandate.doubleCountGuard.totalReportedShares)}
              {p.mandate.doubleCountGuard.reconciles ? "（對賬 ✓）" : "（未對賬，已標記）"}。
            </p>

            {p.fundLens && (
              <>
                <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
                  Fund lens（N-PORT） <span className="text-[12.5px] font-semibold text-[var(--dim)]">同 13F 重疊 · 唔可以相加</span>
                </h4>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {tile("基金 series 數", fmt(p.fundLens.seriesCount, 0), p.fundLens.periodEnd ? `periodEnd ${p.fundLens.periodEnd}` : undefined)}
                  {tile("index_tracking", fmt(p.fundLens.byMandateBucket.index_tracking?.series ?? 0, 0), `${fmtVolume(p.fundLens.byMandateBucket.index_tracking?.shares ?? 0)} 股 · series 名明確寫 index`)}
                  {tile("unclassified", fmt(p.fundLens.byMandateBucket.unclassified?.series ?? 0, 0), `${fmtVolume(p.fundLens.byMandateBucket.unclassified?.shares ?? 0)} 股 · 未分類，唔等於 active`)}
                </div>
                <p className="mt-1.5 rounded-xl bg-[var(--grey-bg)] px-3 py-2 text-[12.5px] font-semibold leading-relaxed text-[var(--dim)]">
                  ⚠ Non-additive：N-PORT fund-series 同 13F manager 係兩個 lens，同一批股份可以同時出現喺兩邊，唔好將 fund lens 股數加落機構持股。
                </p>
                {p.fundLens.topSeries.length > 0 && (
                  <ul className="mt-2 space-y-2 text-sm">
                    {p.fundLens.topSeries.map((t) => (
                      <li key={t.seriesId} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                          <b className="min-w-0">{t.seriesName}</b>
                          <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
                            {t.mandateBucket === "index_tracking" ? "index_tracking" : "unclassified（未分類）"}
                          </span>
                          <span className="ml-auto text-[15px] font-extrabold tabular-nums">{fmtVolume(t.shares)} 股</span>
                        </div>
                        <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                          {t.seriesId} · 市值 US${fmtVolume(t.valueUsd)}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
              Insider（Form 4） <span className="text-[12.5px] font-semibold text-[var(--dim)]">cluster shadow only · 唔入 gate</span>
            </h4>
            {p.insider?.status === "known" && p.insider.cluster30d ? (
              <>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {tile("cluster30d 人數", fmt(p.insider.cluster30d.distinctOfficersDirectors, 0), "唔同 officer/director")}
                  {tile("cluster30d 買入", fmt(p.insider.cluster30d.purchases, 0), `${fmtVolume(p.insider.cluster30d.shares)} 股 · US$${fmtVolume(p.insider.cluster30d.value)}`)}
                  {tile("窗口買入／賣出", `${fmt(p.insider.purchasesInWindow ?? 0, 0)} / ${fmt(p.insider.salesInWindow ?? 0, 0)}`, p.insider.asOf ? `asOf ${p.insider.asOf}` : undefined)}
                </div>
                <p className="mt-1.5 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
                  {p.insider.clusterSignal ? (
                    <b className="text-[var(--accent)]">Cluster signal（shadow）觸發：30 日內 ≥3 個唔同 officer/director open-market 買入（全池 {meta.counts.insiderCluster} 檔）。只係 shadow 診斷，唔入任何 gate。</b>
                  ) : (
                    <>無 cluster signal（shadow）：未達 30 日內 ≥3 個唔同 officer/director 買入門檻。</>
                  )}
                  {" "}Open-market 購買先計，RSU／option code 剔除；insider lens 同 13F 唔可以相加。
                </p>
              </>
            ) : (
              <p className="mt-2 text-sm leading-relaxed text-[var(--dim)]">
                Insider unknown：{OWNERSHIP_REASON_ZH[p.insider?.reason ?? ""] ?? p.insider?.reason ?? "無 Form 4 資料"}。
              </p>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
              DEF 14A group ownership <span className="text-[12.5px] font-semibold text-[var(--dim)]">full universe · directors+officers</span>
            </h4>
            {p.def14a?.status === "parsed" ? (
              <>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {/* Suspect extraction guard: group shares ~100% of
                      outstanding with no stated %, or group % >50,
                      is consistent with picking the total/outstanding
                      row, not the directors+officers group row. */}
                  {(() => {
                    const suspect =
                      (p.def14a.groupPct !== null && p.def14a.groupPct > 50) ||
                      (p.def14a.groupShares !== null &&
                        p.denominator?.sharesOutstanding != null &&
                        p.def14a.groupPct === null &&
                        p.def14a.groupShares > 0.9 * p.denominator.sharesOutstanding);
                    return (
                      <>
                        {tile(
                          "Group 持股",
                          suspect
                            ? "疑似抽錯行"
                            : p.def14a.groupShares !== null
                              ? `${fmtVolume(p.def14a.groupShares)} 股`
                              : "—",
                          suspect
                            ? "抽到接近股本／總數行，唔當 group 持股顯示"
                            : "包 60 日內可取得權利",
                        )}
                        {tile(
                          "Group %",
                          suspect
                            ? "疑似抽錯行"
                            : p.def14a.groupPct !== null
                              ? `${p.def14a.groupPct.toFixed(1)}%`
                              : "未知",
                          suspect ? "要核對 proxy 原文先可信" : "proxy 申報百分比",
                        )}
                      </>
                    );
                  })()}
                  {tile("Filed", p.def14a.filedDate ?? "—", p.def14a.ageDays !== null ? (p.def14a.ageDays >= 0 ? `${fmt(p.def14a.ageDays, 0)} 日前${p.def14a.stale ? " · stale" : ""}` : "cutoff 後申報") : undefined)}
                </div>
                <p className="mt-1.5 text-[11.5px] leading-relaxed tabular-nums text-[var(--dim)]">
                  Full-universe disposition：parsed {meta.def14aDispositions.parsed}（包括疑似抽錯行，顯示時遮蔽）／unknown {meta.def14aDispositions.unknown}／no proxy {meta.def14aDispositions.noProxyFound}（ownership 已知檔 parsed {meta.counts.def14aParsed}）
                  {p.def14a.accession ? ` · accession ${p.def14a.accession}` : ""}。Group extraction best-effort，beneficial ownership 唔等於 13F 機構持股，唔可以相加。
                </p>
              </>
            ) : (
              <p className="mt-2 text-sm leading-relaxed text-[var(--dim)]">
                DEF 14A unknown：{OWNERSHIP_REASON_ZH[p.def14a?.reason ?? ""] ?? p.def14a?.reason ?? "未解析"}（全池 parsed {meta.def14aDispositions.parsed}／unknown {meta.def14aDispositions.unknown}／no proxy {meta.def14aDispositions.noProxyFound}），唔估算 insider 持股存量。
              </p>
            )}

            <h4 className="mt-4 border-t border-[var(--border)] pt-3 text-[15px] font-extrabold">
              SC 13D/G 5%+ 持有人 <span className="text-[12.5px] font-semibold text-[var(--dim)]">獨立 lens · 永遠唔同 13F 相加</span>
            </h4>
            {p.schedule13dg && p.schedule13dg.filings.length > 0 ? (
              <>
                <ul className="mt-2 space-y-2 text-sm">
                  {p.schedule13dg.filings.map((f) => (
                    <li key={`${f.accession}-${f.filedDate}`} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <b className="min-w-0">{f.reportingPerson ?? "Reporting person 未解析"}</b>
                        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">{f.form}</span>
                        <span className="ml-auto text-[15px] font-extrabold tabular-nums">
                          {f.percentOfClass !== null ? `${f.percentOfClass.toFixed(2)}%` : "—"}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[12.5px] tabular-nums text-[var(--dim)]">
                        Filed {f.filedDate} · percent of class {f.percentOfClass !== null ? `${f.percentOfClass.toFixed(2)}%` : "未知（未解析）"}
                        {" · "}{f.parseStatus === "parsed" ? "已解析" : f.parseStatus === "listed" ? "只列出，未解析 cover" : `parse ${f.parseStatus}`}
                        {f.accession && !f.accession.startsWith("listed-") ? ` · accession ${f.accession}` : ""}
                      </p>
                    </li>
                  ))}
                </ul>
                <p className="mt-1.5 rounded-xl bg-[var(--grey-bg)] px-3 py-2 text-[12.5px] font-semibold leading-relaxed text-[var(--dim)]">
                  ⚠ Non-additive：13D/G 係 5%+ beneficial ownership 事件，同 13F manager 持倉重疊，唔好相加；percent 未解析就係未知，唔等於 0%。全池 known {meta.counts.schedule13dgKnown} 檔、percent 解析 {meta.counts.schedule13dgPctParsed} 檔。
                </p>
              </>
            ) : (
              <p className="mt-2 text-sm leading-relaxed text-[var(--dim)]">
                SC 13D/G：{OWNERSHIP_REASON_ZH[p.schedule13dg?.reason ?? ""] ?? p.schedule13dg?.reason ?? "無申報資料"}。未知唔等於無 5%+ 持有人；呢個 lens 同 13F 永遠唔相加。
              </p>
            )}
          </>
        )
      ) : null}
      {d?.challenger && <ChallengerShadowBlock challenger={d.challenger} />}
    </section>
  );
}

// Market-wide institutional report: Python engine SEC 13F aggregate
// over ALL CUSIPs (primary) + SEC 13F pinned-ownership distribution
// (514/518 known) computed server-side from ownership-data.json.
// Yahoo holders are scheduler-only fallback in the per-symbol
// detail, never a distribution sample and never fetched by the UI.
// Official I is the enforced I v1 ledger shown on this card.
type HoldersDistribution = ApiResponse<typeof api, "getHoldersDistribution">;
type InstitutionalMeta = ApiResponse<typeof api, "getScan">["meta"]["institutional"];

function HoldersDistributionCard({ institutional, iPool }: { institutional?: InstitutionalMeta; iPool: ICounts }) {
  const query = useQuery({
    queryKey: ["holders-distribution"],
    queryFn: () => api.getHoldersDistribution({}),
    staleTime: 60 * 1000,
  });
  const d: HoldersDistribution | undefined = query.data;
  const r = d?.report;
  const pctText = (v: number | null) =>
    v === null ? "—" : `${(v * 100).toFixed(1)}%`;
  type DistMetric = HoldersDistribution["report"]["metrics"]["holderCount"];
  const metricRows: [string, string, DistMetric, (v: number | null) => string][] =
    r
      ? [
          ["機構數目", "13F holderCount", r.metrics.holderCount, (v) => (v === null ? "—" : fmt(v, 0))],
          ["機構持股 strict", "分母 ≤7 日（XBRL）", r.metrics.institutionalPctStrict, pctText],
          ["機構持股 approx", "分母 8–30 日，分開計", r.metrics.institutionalPctApprox, pctText],
          ["前十大機構合計", "佔 reported shares，唔係 outstanding", r.metrics.top10PctReported, pctText],
          ["有效持有人數", "effective holders", r.metrics.effectiveHolders, (v) => (v === null ? "—" : fmt(v, 1))],
          ["HHI", "集中度，唔合成評分", r.metrics.hhi, (v) => (v === null ? "—" : v.toFixed(3))],
        ]
      : [];
  const bucketBars = (
    title: string,
    buckets: { label: string; count: number }[],
  ) => {
    const max = Math.max(1, ...buckets.map((b) => b.count));
    return (
      <div className="min-w-0">
        <p className="mb-1.5 text-[12.5px] font-bold text-[var(--dim)]">{title}</p>
        <ul className="space-y-1">
          {buckets.map((b) => (
            <li key={b.label} className="flex items-center gap-2 text-[12.5px] tabular-nums">
              <span className="w-[92px] shrink-0 font-semibold">{b.label}</span>
              <span className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--grey-bg)]">
                <span
                  className="block h-full rounded-full bg-[var(--accent-container)]"
                  style={{ width: `${(b.count / max) * 100}%` }}
                />
              </span>
              <b className="w-8 text-right">{b.count}</b>
            </li>
          ))}
        </ul>
      </div>
    );
  };
  return (
    <section
      id="holders-distribution"
      className="scroll-mt-24 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4"
      aria-label="全市場機構持股報告（Python SEC 13F 全市場 primary；Yahoo scheduler-only fallback）"
    >
      <h2 className="flex flex-wrap items-center gap-2 font-bold">
        全市場機構持股報告
        <span className="text-sm font-semibold text-[var(--dim)]">SEC 13F pinned ownership primary · Yahoo scheduler fallback</span>
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          I v1 enforced · gate 未過
        </span>
        <InfoButton title="全市場機構持股報告說明">
          <p>機構持股已由 Python engine 覆蓋全市場：SEC 官方 13F bulk（2026Q2→Q3）全部 CUSIP 入庫，唔再由 UI 逐檔觸發。個股詳情顯示 518 池入面嗰檔嘅 comparable-panel manager count 同正式 I（I v1 enforced）結果；呢張卡顯示全市場 aggregate、四個分母、I ledger，同 pinned ownership run（own-12393db3d59fd599，報告期 2026-09-30、cutoff 2026-11-30）嘅分佈：known 514/518，ANT／MDLN／SYY／VYLR 無 CUSIP 對照，標 unknown，永不當 0。機構持股 strict 用 7 日內 XBRL 分母（n=246），approx 用 8–30 日分母（n=16）分開標示、唔合併；其餘 252 檔分母 unknown，唔估算。&gt;100%（strict 20 檔、approx 2 檔）係分母／申報不一致，flagged 並剔出中位／四分位／範圍／正常分桶，永不 clamp 做 100%，只喺獨立 flagged bucket 計數。</p>
          <p>I v1（i.public_13f_broadening.v1）enforced 規則：H1≥20 且增減≥max(5, ceil(5% H0))，cohort 解析≥95%（今季 8,794/8,962 = 98.13%）。Ledger 通過 {institutional?.iShadow.pass}／未通過 {institutional?.iShadow.fail}／未知 {institutional?.iShadow.unknown}（OKE、XOM artifact，VYLR 無對照）／不適用 {institutional?.iShadow.not_applicable} = {institutional?.iShadow.total}。未知永不迫做 pass/fail；ownership%／top-1 只係 diagnostics，永不做 gate。</p>
          <p>I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）。Ledger 係 518 檔機構 universe；現掃描池因 ANT／MDLN 加入係通過 {iPool.pass}／未通過 {iPool.fail}／未知 {iPool.unknown}。完整通過要七項全 pass，本次快照 M 全池未通過，所以仍然 0 檔。持有人係季度報告、滯後約 45 日，唔係即時；下方 ownership 分佈只係 diagnostics，唔做 I gate，亦唔合成評分。</p>
        </InfoButton>
        <span className="ml-auto rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">UI 唔觸發 fetch</span>
      </h2>
      {institutional && (
        <div className="mt-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[
              ["全市場 CUSIP", fmt(institutional.aggregateCusips, 0)],
              ["今季有持倉", fmt(institutional.aggregateCurrentCusips, 0)],
              ["持倉行數（兩季）", fmt(institutional.holdingRows, 0)],
              ["Comparable panel", fmt(institutional.comparablePanelManagers, 0)],
            ].map(([label, value]) => (
              <div key={label} className="rounded-xl bg-[var(--bg)] px-3 py-2">
                <div className="text-[12px] font-semibold text-[var(--faint)]">{label}</div>
                <div className="text-[17px] font-extrabold tabular-nums">{value}</div>
              </div>
            ))}
          </div>
          <p className="mt-2 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
            QoQ 分類（panel manager 增減）：擴闊 {fmt(institutional.comparisons.broadening, 0)} · 收窄 {fmt(institutional.comparisons.narrowing, 0)} · 新出現 {fmt(institutional.comparisons.new, 0)} · 退出 {fmt(institutional.comparisons.exited, 0)} · 不變 {fmt(institutional.comparisons.unchanged, 0)}（合共 {fmt(institutional.aggregateCusips, 0)} CUSIP，描述 only）。
          </p>
          <p className="mt-1 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
            分母：申報清單對賬 {fmt(institutional.denominators.inventoryActual, 0)}/{fmt(institutional.denominators.inventoryExpected, 0)}（{institutional.denominators.reconciliationStatus}）· 有效 manager {fmt(institutional.denominators.effectiveManagers, 0)}（notice {fmt(institutional.denominators.noticeManagers, 0)}）· 申報進度 panel {fmt(institutional.comparablePanelManagers, 0)}/{fmt(institutional.priorManagersReported, 0)} · 對照 {institutional.denominators.mappingWithCusip}/{institutional.denominators.mappingSecurities} 檔有 CUSIP。歷史回填尚欠 {institutional.backfillMissingPeriods.length} 季（{institutional.backfillMissingPeriods.join("、")}，未下載，唔估算）。恢復演練 {institutional.drills.checks}/{institutional.drills.checks} {institutional.drills.status}。
          </p>
          <div className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5" aria-label="I v1 enforced ledger">
            <p className="flex flex-wrap items-center gap-2 text-[13.5px] font-extrabold">
              I v1 enforced ledger（正式 I）
              <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
                {institutional.iShadow.version} · {institutional.iShadow.periodPrev} → {institutional.iShadow.periodCurr}
              </span>
            </p>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                ["I 通過", fmt(institutional.iShadow.pass, 0)],
                ["I 未通過", fmt(institutional.iShadow.fail, 0)],
                ["I 未知", fmt(institutional.iShadow.unknown, 0)],
                ["不適用／總數", `${fmt(institutional.iShadow.not_applicable, 0)}／${fmt(institutional.iShadow.total, 0)}`],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl bg-white px-3 py-2">
                  <div className="text-[12px] font-semibold text-[var(--faint)]">{label}</div>
                  <div className="text-[17px] font-extrabold tabular-nums">{value}</div>
                </div>
              ))}
            </div>
            <p className="mt-2 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
              規則：H1≥{institutional.iShadow.minManagers} 且增減≥max(5, ceil(5% H0))；cohort 解析 {fmt(institutional.iShadow.cohortResolved, 0)}/{fmt(institutional.iShadow.cohortReference, 0)} = {institutional.iShadow.cohortResolutionPct}%（門檻 95%）。未知 {institutional.iShadow.unknown} 檔：OKE、XOM artifact，VYLR 無對照，永不迫做 pass/fail。Ledger 對賬 {institutional.iShadow.total}/{institutional.iShadow.expected} {institutional.iShadow.reconciles ? "✓" : "✗"}。Promotion gate：{institutional.iShadow.promotionGate}。可喺篩選工具用「I 機構支持」條件篩選（另有「I v1（13F 廣度）」條件保留 provenance，結果相同）。
            </p>
          </div>
        </div>
      )}
      {query.isLoading ? (
        <p className="mt-2 text-sm text-[var(--dim)]">載入分佈報告中…</p>
      ) : query.isError ? (
        <div className="mt-2 text-sm">
          <p className="font-semibold text-[var(--red)]">
            分佈報告載入失敗：{query.error instanceof Error ? query.error.message : "未知錯誤"}
          </p>
          <button
            type="button"
            aria-label="重試載入機構持股分佈報告"
            onClick={() => void query.refetch()}
            className="mt-2 rounded-full border border-[var(--accent)] px-3 font-bold text-[var(--accent)]"
          >
            重試
          </button>
        </div>
      ) : r ? (
        <>
          <p className="mt-3 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
            SEC 13F ownership 分佈：dispositions <b className="text-[var(--text)]">{r.knownCount + r.unknownCount}/{r.poolSize} 檔</b>（known {r.knownCount}，覆蓋 {r.coveragePct.toFixed(1)}% · unknown {r.unknownCount} 檔：{r.unknownSymbols.join("／")}，無 CUSIP 對照，唔當 0）· 報告期 {r.periodOfReport}（季度、滯後）· cutoff {r.cutoffAt.slice(0, 10)} · run {r.runId}
          </p>
          <p className="mt-1 text-[12.5px] leading-relaxed tabular-nums text-[var(--dim)]">
            分母：strict ≤7 日 n={r.metrics.institutionalPctStrict.eligibleN} · approx 8–30 日 n={r.metrics.institutionalPctApprox.eligibleN}（分開計）· 其餘 {r.denominatorNoUsableCount} 檔分母 unknown，唔估算。&gt;100%：strict {r.metrics.institutionalPctStrict.excludedOver100Count} 檔、approx {r.metrics.institutionalPctApprox.excludedOver100Count} 檔，分母／申報不一致，flagged 並剔出中位／四分位／範圍／正常分桶（唔 clamp），只喺獨立 flagged bucket 計數。
          </p>
          <div className="mt-3">
            <table className="w-full text-[12px] tabular-nums sm:text-[12.5px]" aria-label="SEC 13F 機構持股分佈統計">
              <thead>
                <tr className="text-left text-[var(--faint)]">
                  <th className="py-1 pr-2 font-semibold">指標（n）</th>
                  <th className="py-1 pr-2 font-semibold">中位</th>
                  <th className="py-1 pr-2 font-semibold">P25–P75</th>
                  <th className="py-1 font-semibold">範圍</th>
                </tr>
              </thead>
              <tbody>
                {metricRows.map(([label, detail, m, format]) => (
                  <tr key={label} className="border-t border-[var(--border)] align-top">
                    <td className="py-1.5 pr-2 font-semibold">
                      {label}（{m.eligibleN}）
                      <span className="block text-[11px] font-normal leading-snug text-[var(--faint)]">
                        {detail}
                        {m.excludedOver100Count > 0 && <> · 統計計入 {m.n}，&gt;100% {m.excludedOver100Count} 檔 flagged 剔出</>}
                      </span>
                    </td>
                    <td className="py-1.5 pr-2 font-extrabold">{format(m.median)}</td>
                    <td className="py-1.5 pr-2">{format(m.p25)} – {format(m.p75)}</td>
                    <td className="py-1.5">{format(m.min)} – {format(m.max)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
            {bucketBars("機構持股 strict 分佈", r.institutionalPctBuckets)}
            {bucketBars("機構數目分佈", r.holderCountBuckets)}
          </div>
          {d && (
            <details className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5">
              <summary className="cursor-pointer text-[12.5px] font-bold text-[var(--dim)]">
                Yahoo fallback diagnostics（stale · 唔計入分佈／中位／I）
              </summary>
              <p className="mt-1.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                Yahoo 只係 scheduler-only fallback（詳情逐檔 labelled），唔再做分佈樣本，UI 唔 fetch、唔 enqueue。已快取 {d.yahooDiagnostic.cachedCount}/{d.yahooDiagnostic.poolSize} 檔（覆蓋 {d.yahooDiagnostic.coveragePct.toFixed(1)}%，尚餘 {d.yahooDiagnostic.remainingCount} 檔未有快取）
                {d.yahooDiagnostic.reportDateMax && <> · 報告日期 {d.yahooDiagnostic.reportDateMin && d.yahooDiagnostic.reportDateMin !== d.yahooDiagnostic.reportDateMax ? `${d.yahooDiagnostic.reportDateMin} 至 ` : ""}{d.yahooDiagnostic.reportDateMax}（季度、滯後）</>}
                {d.yahooDiagnostic.fetchedAtMax && <> · 最近取得 {fmtRefreshedAt(d.yahooDiagnostic.fetchedAtMax)}</>}
                {d.yahooDiagnostic.over100Count > 0 && <> · 機構持股 &gt;100% 有 {d.yahooDiagnostic.over100Count} 檔（diagnostic 照收 unclipped{d.yahooDiagnostic.over100MaxPct !== null && <>，最高 {(d.yahooDiagnostic.over100MaxPct * 100).toFixed(1)}%</>}，永不 canonical／中位／I）</>}
                。Stale fallback，只作對照，唔入 screener／export 預設。
              </p>
              {d.yahooDiagnostic.over100Symbols.length > 0 && (
                <p className="mt-1 text-[11.5px] leading-relaxed tabular-nums text-[var(--faint)]">
                  &gt;100% 代號：{d.yahooDiagnostic.over100Symbols.join("／")}
                </p>
              )}
            </details>
          )}
          {d && (
            <details className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5">
              <summary className="cursor-pointer text-[12.5px] font-bold text-[var(--dim)]">
                Diagnostic summary：conflict audit + prospectus pilot + batch2（shadow/diagnostic only · 唔計入 I）
              </summary>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div className="rounded-xl bg-white px-3 py-2">
                  <div className="text-[12px] font-semibold text-[var(--faint)]">
                    1 · Conflict audit checkpoint（{d.diagnosticSummary.conflictAudit.batchId}）
                  </div>
                  <div className="mt-1 text-[15px] font-extrabold tabular-nums">
                    Precision {d.diagnosticSummary.conflictAudit.precision.toFixed(3)} · Recall{" "}
                    {d.diagnosticSummary.conflictAudit.recall.toFixed(2)}
                  </div>
                  <p className="mt-0.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                    {d.diagnosticSummary.conflictAudit.labelled}-case blinded batch（凍結{" "}
                    {d.diagnosticSummary.conflictAudit.frameSize}-case frame 加權：TP{" "}
                    {d.diagnosticSummary.conflictAudit.weightedTp}／FP{" "}
                    {d.diagnosticSummary.conflictAudit.weightedFp}／FN{" "}
                    {d.diagnosticSummary.conflictAudit.weightedFn}），兩位 blinded agent
                    reviewers（唔係 human adjudication），agreement raw／kappa{" "}
                    {d.diagnosticSummary.conflictAudit.agreementRaw.toFixed(2)}／
                    {d.diagnosticSummary.conflictAudit.agreementKappa.toFixed(2)}、分歧{" "}
                    {d.diagnosticSummary.conflictAudit.disagreements}。Comparable{" "}
                    {d.diagnosticSummary.conflictAudit.comparable}／insufficient evidence{" "}
                    {d.diagnosticSummary.conflictAudit.insufficientEvidence}；material
                    contradiction {d.diagnosticSummary.conflictAudit.materialContradiction}／minor{" "}
                    {d.diagnosticSummary.conflictAudit.minorDiscrepancy}／no contradiction{" "}
                    {d.diagnosticSummary.conflictAudit.noContradiction}。Checkpoint，唔係
                    validation。決定：<b className="text-[var(--text)]">revise_and_reshadow</b>
                    ——material-conflict flag 過度 flag，修訂再 shadow 之前維持 diagnostic。
                  </p>
                </div>
                <div className="rounded-xl bg-white px-3 py-2">
                  <div className="text-[12px] font-semibold text-[var(--faint)]">
                    2 · Prospectus mandate pilot（{d.diagnosticSummary.prospectusPilot.observationPeriod} · cutoff{" "}
                    {d.diagnosticSummary.prospectusPilot.cutoff}）
                  </div>
                  <div className="mt-1 text-[15px] font-extrabold tabular-nums">
                    Supported {d.diagnosticSummary.prospectusPilot.supported}/
                    {d.diagnosticSummary.prospectusPilot.pilotSize} · gate 通過 ✓
                  </div>
                  <p className="mt-0.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                    {d.diagnosticSummary.prospectusPilot.suspectedIndex} suspected index +{" "}
                    {d.diagnosticSummary.prospectusPilot.suspectedActive} suspected active，
                    只用 prospectus mandate 語言、每 series 兩個 signoff。Supported index{" "}
                    {d.diagnosticSummary.prospectusPilot.supportedIndex}／supported active{" "}
                    {d.diagnosticSummary.prospectusPilot.supportedActive}／unclassified{" "}
                    {d.diagnosticSummary.prospectusPilot.unclassified}（
                    {d.diagnosticSummary.prospectusPilot.unclassifiedSeries}
                    無明確 mandate 語言，照實唔標籤）。Gate{" "}
                    {d.diagnosticSummary.prospectusPilot.gate} 已過；只係 pilot
                    證據，唔推 manager mandate、唔全池套 label，擴展要另行決定。
                  </p>
                </div>
                <div className="rounded-xl bg-white px-3 py-2">
                  <div className="text-[12px] font-semibold text-[var(--faint)]">
                    3 · Prospectus batch 2 擴展（{d.diagnosticSummary.prospectusBatch2.observationPeriod} · cutoff{" "}
                    {d.diagnosticSummary.prospectusBatch2.cutoff}）
                  </div>
                  <div className="mt-1 text-[15px] font-extrabold tabular-nums">
                    SupportedFinal {d.diagnosticSummary.prospectusBatch2.supportedFinal}/
                    {d.diagnosticSummary.prospectusBatch2.batchSize} · final（{d.diagnosticSummary.prospectusBatch2.signoffReviewers} 個 independent signoff reviewers agreed {d.diagnosticSummary.prospectusBatch2.signoffAgreement}/{d.diagnosticSummary.prospectusBatch2.batchSize}）
                  </div>
                  <p className="mt-0.5 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                    Pilot 之後下一批 40 series，queue 喺讀任何 batch2 prospectus 之前已凍結。
                    Suspected index {d.diagnosticSummary.prospectusBatch2.suspectedIndex}（eligible pool{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedIndexEligiblePool} 已用盡，quota{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedIndexQuota}）supportedFinal{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedIndexSupportedFinal}／unclassified{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedIndexUnclassified}；suspected active{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedActive} supportedFinal{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedActiveSupportedFinal}／unclassified{" "}
                    {d.diagnosticSummary.prospectusBatch2.suspectedActiveUnclassified}。
                    Disposition：supported index {d.diagnosticSummary.prospectusBatch2.supportedIndexDisposition}／
                    supported active {d.diagnosticSummary.prospectusBatch2.supportedActiveDisposition}／
                    unclassified {d.diagnosticSummary.prospectusBatch2.unclassified}（無明確 mandate 語言照實唔估）。
                    擴展 batch 無 aggregate gate；兩個 independent signoff reviewers agreed 40/40，supportedFinal 26/40 係 final（唔係 pre-signoff），唔推 manager mandate、唔全池套 label。
                  </p>
                </div>
              </div>
              <p className="mt-2 text-[11.5px] leading-relaxed text-[var(--dim)]">
                三項都係 shadow/diagnostic only：唔改正式 I v1（enforced，ledger {institutional ? `${institutional.iShadow.pass}／${institutional.iShadow.fail}／${institutional.iShadow.unknown}` : "見上方"}）、
                唔入 screener row badge、preset、CSV/export，亦唔改 live CAN SLIM count。
              </p>
            </details>
          )}
        </>
      ) : null}
    </section>
  );
}

type ChartData = NonNullable<ApiResponse<typeof api, "getChart">["chart"]>;

function CandleChartPatternSections({ stock: s }: { stock: Stock }) {
  const chartRows: { role: string; p: ChartPattern }[] = [
    ...(s.chartPat.primary ? [{ role: "主形態", p: s.chartPat.primary }] : []),
    ...s.chartPat.secondary.map((p) => ({ role: "次形態", p })),
  ];
  return (
    <>
      <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="蠟燭形態">
        <h3 className="flex flex-wrap items-center gap-2 font-extrabold">
          蠟燭形態 <span className="text-sm font-semibold text-[var(--dim)]">近 3 日 · {s.candle.version}</span>
          <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">未驗證 · 非交易訊號</span>
          <InfoButton title="蠟燭形態 v2 說明">
            <p>每訊號並列標籤：bias（看漲／看跌／中性）、短線趨勢（5 日回報＋收市對 SMA10）、宏觀趨勢（收市對 SMA50，只作標籤、唔做硬門檻）、待確認標記。唔合成單一分數。</p>
            <p>強度階梯：★ 形態本身；★★ 加 context 吻合（反轉形態出現喺對應回調／反彈、延續形態順短線趨勢、十字星喺 20 日高低位）；★★★ 再加近關鍵位（樞紐／支撐阻力 1 ATR 內）同量能確認（量 ≥ 前 20 日均量 1.2×）。</p>
            <p>量能門檻只適用吞沒、刺透、烏雲蓋頂、早晨／黃昏之星、大陽／大陰燭；猶豫形態（十字星、孕線、錘頭、倒錘頭、吊人、流星）照出訊號並標「待確認」，要下一支燭確認先算數。</p>
            <p>描述性偵測，未經回測驗證，非交易訊號；參數凍結，前向記錄足夠樣本先修剪。</p>
          </InfoButton>
        </h3>
        <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
          {s.candle.shortTrend && s.candle.macroTrend ? (
            <>
              短線趨勢 {TREND_ZH[s.candle.shortTrend] ?? s.candle.shortTrend} · 宏觀趨勢{" "}
              {TREND_ZH[s.candle.macroTrend] ?? s.candle.macroTrend}
              {s.candle.sma50 !== null && <> · SMA50 {fmt(s.candle.sma50)}</>}
            </>
          ) : (
            "資料不足，未判定趨勢背景"
          )}
        </p>
        {s.candle.signals.length === 0 ? (
          <p className="mt-2 text-sm text-[var(--dim)]">
            {s.candle.status === "insufficient_data"
              ? "資料不足，未判定蠟燭形態。"
              : "近 3 日無蠟燭形態訊號。"}
          </p>
        ) : (
          <ul className="mt-2 space-y-2 text-sm">
            {[...s.candle.signals]
              .sort((a, b) => a.barsAgo - b.barsAgo || b.strength - a.strength)
              .map((sig, i) => (
                <li
                  key={`${sig.key}-${sig.barsAgo}-${i}`}
                  className="rounded-xl bg-[var(--bg)] px-3 py-2"
                >
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <b>{sig.nameZh}</b>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                        sig.bias === "bullish"
                          ? "bg-[var(--green-bg)] text-[var(--green)]"
                          : sig.bias === "bearish"
                            ? "bg-[var(--red-bg)] text-[var(--red)]"
                            : "bg-[var(--grey-bg)] text-[var(--dim)]"
                      }`}
                    >
                      {DIRECTION_ZH[sig.bias] ?? sig.bias}
                    </span>
                    <span aria-label={`強度 ${sig.strength} 星`} className="text-[var(--accent)]">
                      {"★".repeat(sig.strength)}
                      <span className="text-[var(--border)]">{"☆".repeat(Math.max(0, 3 - sig.strength))}</span>
                    </span>
                    {sig.needsConfirm && (
                      <span className="rounded-full bg-[#b7791f] px-2 py-0.5 text-[11px] font-bold text-white">
                        待確認
                      </span>
                    )}
                    <span className="text-[var(--dim)]">
                      {sig.barsAgo === 0 ? "今日" : `${sig.barsAgo} 個交易日前`}
                    </span>
                  </div>
                  <p className="mt-1 text-[12.5px] text-[var(--dim)]">
                    短線 {TREND_ZH[sig.shortTrend] ?? sig.shortTrend} · 宏觀{" "}
                    {TREND_ZH[sig.macroTrend] ?? sig.macroTrend} · 量能
                    {sig.volumeConfirm ? "已確認 ✓" : "未確認"}
                    {sig.nearKeyLevel && " · 近關鍵位"}
                  </p>
                </li>
              ))}
          </ul>
        )}
      </section>

      <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="圖表形態">
<h3 className="flex flex-wrap items-center gap-2 font-extrabold">
          圖表形態 <span className="text-sm font-semibold text-[var(--dim)]">{s.chartPat.version}</span>
          <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">未驗證 · 非交易訊號</span>
          <InfoButton title="蠟燭與圖表形態說明"><p>圖表形態 muse.chart_patterns.v2（含楔形、擴散頂／底、管狀頂／底、高而緊旗形、島形反轉）為描述性偵測，未經回測驗證；屬結構描述，非交易訊號。量度目標為形態高度投射，非預測；投射到非正數、觸發價錯誤一邊或逾 100% 距離時顯示「—」。已確認但已離觸發價逾 5% 標「已延伸」，同啱啱確認分開。各標籤並列，唔合成單一分數。</p></InfoButton>
        </h3>
        {chartRows.length === 0 ? (
          <p className="mt-2 text-sm text-[var(--dim)]">
            {s.chartPat.status === "insufficient_data"
              ? "資料不足，未判定圖表形態。"
              : "無圖表形態（no_setup）。"}
          </p>
        ) : (
          <ul className="mt-2 space-y-3">
            {chartRows.map(({ role, p }, i) => (
              <li key={`${role}-${p.pattern}-${i}`} className="rounded-xl bg-[var(--bg)] px-3 py-2.5">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                  <span className="text-[12px] font-bold text-[var(--faint)]">{role}</span>
                  <b className="text-[15px]">{p.nameZh}</b>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                      p.direction === "bullish"
                        ? "bg-[var(--green-bg)] text-[var(--green)]"
                        : p.direction === "bearish"
                          ? "bg-[var(--red-bg)] text-[var(--red)]"
                          : "bg-[var(--grey-bg)] text-[var(--dim)]"
                    }`}
                  >
                    {DIRECTION_ZH[p.direction] ?? p.direction}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                      p.extended
                        ? "bg-[var(--grey-bg)] text-[var(--dim)]"
                        : "bg-[var(--accent-soft)] text-[var(--accent)]"
                    }`}
                  >
                    {p.statusLabel}
                  </span>
                  {p.label && <span className="text-[12px] text-[var(--dim)]">{p.label}</span>}
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-sm tabular-nums sm:grid-cols-3">
                  <div><dt className="text-[12px] text-[var(--faint)]">頸線／樞紐</dt><dd className="font-bold">{fmt(p.neckline ?? p.pivot)}</dd></div>
                  <div><dt className="text-[12px] text-[var(--faint)]">失效價</dt><dd className="font-bold">{fmt(p.invalidation)}</dd></div>
                  <div><dt className="text-[12px] text-[var(--faint)]">距頸線</dt><dd className="font-bold">{p.distPct === null ? "—" : `${p.distPct >= 0 ? "+" : ""}${p.distPct.toFixed(2)}%`}</dd></div>
                  <div><dt className="text-[12px] text-[var(--faint)]">量度目標</dt><dd className="font-bold">{fmt(p.target)}</dd></div>
                </dl>
              </li>
            ))}
          </ul>
        )}
        <StructureEvidence stock={s} />
      </section>
    </>
  );
}

function StructureEvidence({ stock: s }: { stock: Stock }) {
  const st = s.structure;
  const signed = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
  const zoneText = (
    z: Stock["structure"]["sr"]["support"],
  ): string =>
    z ? `${fmt(z.low)}–${fmt(z.high)}（${signed(z.distPct)} · ${z.touches}次觸碰）` : "—";
  const multipleText = (
    m: Stock["structure"]["multipleTop"],
  ): string =>
    m
      ? `${fmt(m.level)}（${signed(m.distPct)} · ${m.touches}次觸碰 · 最近 ${m.lastTouchBarsAgo} 日前）`
      : "無（pilot定義）";
  const dirZh = (d: string) => (d === "up" ? "上升" : d === "down" ? "下降" : "橫行");
  return (
    <div className="mt-3 border-t border-[var(--border)] pt-3">
      <h4 className="flex flex-wrap items-center gap-2 text-sm font-extrabold">
        結構證據 Horizontal S/R · TL · Multiple
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          自行計算 · 描述性 · 未驗證
        </span>
        <InfoButton title="結構證據說明">
          <p>自行由本次快照逐檔圖表數據計算（{st.version}），唔係 Finviz 標籤，未經回測驗證，非交易訊號；觸碰次數只作證據，唔合成強弱分數。</p>
          <p>Horizontal S/R：最近支撐／阻力區（區中點距現價）。TL：已確認轉折趨勢線外推至最後一棒，斜率 ±0.5%/20日內為橫行。Multiple Top/Bottom（pilot）：≥3 個已確認 swing（±3日）喺 1% 帶寬內、相隔≥8日、最近觸碰≤40日、水平距現價 −3%~+8%（底鏡像）、中間回撤≥3%。Channel 方向：只適用已有通道形態，近60日收市回歸斜率 ±1%/20日內為橫行。</p>
        </InfoButton>
      </h4>
      <dl className="mt-2 grid grid-cols-1 gap-x-3 gap-y-1.5 text-sm tabular-nums sm:grid-cols-2">
        <div><dt className="text-[12px] text-[var(--faint)]">最近支撐區</dt><dd className="font-bold">{zoneText(st.sr.support)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">最近阻力區</dt><dd className="font-bold">{zoneText(st.sr.resistance)}</dd></div>
        {st.sr.atPrice && (
          <div><dt className="text-[12px] text-[var(--faint)]">現價所在區</dt><dd className="font-bold">{zoneText(st.sr.atPrice)}</dd></div>
        )}
        <div>
          <dt className="text-[12px] text-[var(--faint)]">S/R 區總數</dt>
          <dd className="font-bold">共 {st.sr.zoneCount} 區 · 最多觸碰 {st.sr.maxTouches} 次</dd>
        </div>
        <div>
          <dt className="text-[12px] text-[var(--faint)]">趨勢線 TL</dt>
          <dd className="font-bold">
            {st.trendlines.length === 0
              ? "無趨勢線"
              : st.trendlines.map((t) =>
                  `${t.kind === "resistance" ? "TL Resistance" : "TL Support"} ${dirZh(t.direction)} ${signed(t.slopePctPer20)}/20日（投影 ${fmt(t.projected)}，${signed(t.distPct)}）`,
                ).join("；")}
          </dd>
        </div>
        <div><dt className="text-[12px] text-[var(--faint)]">Multiple Top 多重頂</dt><dd className="font-bold">{multipleText(st.multipleTop)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">Multiple Bottom 多重底</dt><dd className="font-bold">{multipleText(st.multipleBottom)}</dd></div>
        {st.channel && (
          <div>
            <dt className="text-[12px] text-[var(--faint)]">Channel 通道方向</dt>
            <dd className="font-bold">
              {st.channel.direction === "up" ? "Channel Up 上升" : st.channel.direction === "down" ? "Channel Down 下降" : "橫行"}
              （斜率 {signed(st.channel.slopePctPer20)}/20日）
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

function PatternSection({ stock: s }: { stock: Stock }) {
  const chartQ = useQuery({
    queryKey: ["chart", s.symbol],
    queryFn: () => api.getChart({ symbol: s.symbol }),
    enabled: true,
  });
  const pat = s.pat;
  return (
    <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="形態與 K 線圖">
      <h3 className="font-extrabold">
        形態（Phase 2）
        {patternBadge(s) ? (
          <span className={`ml-2 rounded-full px-2 py-0.5 align-middle text-[11px] font-bold ${patternBadge(s)?.cls}`}>
            {patternBadge(s)?.label}
          </span>
        ) : (
          <span className="ml-2 text-sm font-semibold text-[var(--dim)]">{patternStateZh(s)}</span>
        )}
      </h3>
      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-sm tabular-nums sm:grid-cols-3">
        <div><dt className="text-[12px] text-[var(--faint)]">形態樞紐</dt><dd className="font-bold">{fmt(pat.pivot)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">失效價</dt><dd className="font-bold">{fmt(pat.invalidation)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">距形態樞紐</dt><dd className="font-bold">{pat.distPct === null ? "—" : `${pat.distPct >= 0 ? "+" : ""}${pat.distPct.toFixed(2)}%`}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">ATR14</dt><dd className="font-bold">{fmt(pat.atr14, 4)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">收縮幅度</dt><dd className="font-bold">{pat.contractions.length ? pat.contractions.map((c) => `${(c * 100).toFixed(1)}%`).join(" → ") : "—"}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">前置上升趨勢</dt><dd className="font-bold">{pat.trendOk === null ? "—" : pat.trendOk ? "符合" : "未符合"}</dd></div>
        {pat.triggeredAt && <div><dt className="text-[12px] text-[var(--faint)]">觸發日</dt><dd className="font-bold">{pat.triggeredAt}</dd></div>}
        {pat.confirmedAt && <div><dt className="text-[12px] text-[var(--faint)]">確認日</dt><dd className="font-bold">{pat.confirmedAt}</dd></div>}
        {pat.confirmVolRatio !== null && <div><dt className="text-[12px] text-[var(--faint)]">確認量比</dt><dd className="font-bold">{fmt(pat.confirmVolRatio)}×</dd></div>}
      </dl>
      <div className="mt-3">
        {chartQ.isPending ? (
          <p className="py-8 text-center text-sm text-[var(--dim)]">載入 K 線圖中…</p>
        ) : chartQ.data?.chart ? (
          <CandleChart chart={chartQ.data.chart} />
        ) : (
          <p className="rounded-xl bg-[var(--bg)] px-3 py-4 text-center text-sm text-[var(--dim)]">
            未能載入此檔 K 線數據，請關閉詳情後重試。
          </p>
        )}
      </div>
<p className="mt-3 flex items-center gap-2 text-[12px] text-[var(--faint)]">
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 font-bold text-[var(--dim)]">未驗證 · 非買入建議</span>
        <InfoButton title="形態與 K 線圖說明">
          <p>形態參數 {pat.version} 未經回測驗證，候選非買入建議。</p>
          <p>綠色虛線＝形態樞紐，紅色虛線＝失效價，金色帶＝支撐／阻力區，紫線＝已確認轉折點趨勢線（防回填：只用當日已確認轉折）。</p>
        </InfoButton>
      </p>
    </section>
  );
}

function CandleChart({ chart }: { chart: ChartData }) {
  const bars = chart.bars;
  const W = 360;
  const H = 230;
  const padL = 4;
  const padR = 44;
  const padT = 8;
  const priceH = 168;
  const volTop = padT + priceH + 6;
  const volH = 34;
  let lo = Math.min(...bars.map((b) => b[3]));
  let hi = Math.max(...bars.map((b) => b[2]));
  for (const v of [chart.pivot, chart.invalidation]) {
    if (v !== null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  }
  const span = hi - lo || 1;
  lo -= span * 0.04; hi += span * 0.04;
  const x = (i: number) => padL + ((i + 0.5) / bars.length) * (W - padL - padR);
  const y = (v: number) => padT + (1 - (v - lo) / (hi - lo)) * priceH;
  const bw = Math.max(1.2, ((W - padL - padR) / bars.length) * 0.62);
  const maxVol = Math.max(...bars.map((b) => b[5]), 1);
  const first = bars[0];
  const last = bars[bars.length - 1];
  return (
    <figure className="m-0">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img"
        aria-label={`${chart.symbol} 最近 ${bars.length} 日 K 線圖，${first?.[0] ?? ""} 至 ${last?.[0] ?? ""}${chart.pivot !== null ? `，形態樞紐 ${fmt(chart.pivot)}` : ""}${chart.invalidation !== null ? `，失效價 ${fmt(chart.invalidation)}` : ""}`}>
        {chart.srZones.map((z, i) => (
          <rect key={i} x={padL} width={W - padL - padR} y={y(z.high)} height={Math.max(1.5, y(z.low) - y(z.high))}
            fill="rgba(154,52,18,.16)" />
        ))}
        {bars.map((b, i) => {
          const up = b[4] >= b[1];
          const col = up ? "#006a63" : "#ba1a1a";
          return (
            <g key={b[0]}>
              <line x1={x(i)} x2={x(i)} y1={y(b[2])} y2={y(b[3])} stroke={col} strokeWidth={0.8} />
              <rect x={x(i) - bw / 2} width={bw} y={y(Math.max(b[1], b[4]))}
                height={Math.max(1, Math.abs(y(b[1]) - y(b[4])))} fill={col} />
              <rect x={x(i) - bw / 2} width={bw} y={volTop + volH - (b[5] / maxVol) * volH}
                height={(b[5] / maxVol) * volH} fill={up ? "rgba(0,106,99,.35)" : "rgba(186,26,26,.35)"} />
            </g>
          );
        })}
        {chart.trendlines.map((t, i) => (
          <line key={i} x1={x(Math.max(0, t.fromIdx))} y1={y(t.fromPrice)}
            x2={x(Math.min(bars.length - 1, t.toIdx))} y2={y(t.toPrice)}
            stroke="#6d4fc2" strokeWidth={1.4} strokeDasharray="1 0" opacity={0.85} />
        ))}
        {chart.pivot !== null && (
          <g>
            <line x1={padL} x2={W - padR} y1={y(chart.pivot)} y2={y(chart.pivot)} stroke="#006a63" strokeWidth={1.4} strokeDasharray="5 3" />
            <text x={W - padR + 3} y={y(chart.pivot) - (chart.invalidation !== null && Math.abs(y(chart.pivot) - y(chart.invalidation)) < 14 ? 4 : -3)} fontSize={9} fill="#006a63" fontWeight={700}>{fmt(chart.pivot)}</text>
          </g>
        )}
        {chart.invalidation !== null && (
          <g>
            <line x1={padL} x2={W - padR} y1={y(chart.invalidation)} y2={y(chart.invalidation)} stroke="#ba1a1a" strokeWidth={1.4} strokeDasharray="5 3" />
            <text x={W - padR + 3} y={y(chart.invalidation) + (chart.pivot !== null && Math.abs(y(chart.pivot) - y(chart.invalidation)) < 14 ? 11 : 3)} fontSize={9} fill="#ba1a1a" fontWeight={700}>{fmt(chart.invalidation)}</text>
          </g>
        )}
        <text x={W - padR + 3} y={padT + 8} fontSize={9} fill="#715952">{fmt(hi)}</text>
        <text x={W - padR + 3} y={padT + priceH} fontSize={9} fill="#715952">{fmt(lo)}</text>
        <text x={padL} y={H - 2} fontSize={9} fill="#715952">{first?.[0] ?? ""}</text>
        <text x={W - padR} y={H - 2} fontSize={9} fill="#715952" textAnchor="end">{last?.[0] ?? ""}</text>
      </svg>
      <figcaption className="mt-1 flex flex-wrap gap-x-3 text-[11.5px] text-[var(--dim)]">
        <span>最近 {bars.length} 日 K 線＋成交量</span>
        {chart.pivot !== null && <span className="text-[var(--green)]">- - 形態樞紐 {fmt(chart.pivot)}</span>}
        {chart.invalidation !== null && <span className="text-[var(--red)]">- - 失效價 {fmt(chart.invalidation)}</span>}
        {chart.srZones.length > 0 && <span>金帶 支撐／阻力（{chart.srZones.length} 區）</span>}
        {chart.trendlines.length > 0 && <span>紫線 趨勢線（{chart.trendlines.length}）</span>}
        <span>ATR14 {fmt(chart.atr14, 4)}</span>
      </figcaption>
    </figure>
  );
}

type Meta = Scan["meta"];

function fearGreedZh(rating: string): string {
  const map: Record<string, string> = {
    "extreme fear": "極度恐懼",
    fear: "恐懼",
    neutral: "中性",
    greed: "貪婪",
    "extreme greed": "極度貪婪",
  };
  return map[rating.toLowerCase()] ?? rating;
}

// Semicircle gauge: 5 EVEN strips (0–20 / 20–40 / 40–60 / 60–80 / 80–100,
// 36° each). No pointer — colour fills each strip up to the reading and the
// unreached part stays grey. The reading itself sits inside the semicircle.
// (Rating label still follows CNN's 25/45/55/75 bands; strips are scale only.)
function Gauge({ score, rating, label }: { score: number; rating: string; label: string }) {
  const cx = 100;
  const cy = 90;
  const r = 78;
  const clamped = Math.max(0, Math.min(100, score));
  const pt = (v: number) => {
    const a = Math.PI * (1 - v / 100);
    return [cx + r * Math.cos(a), cy - r * Math.sin(a)] as const;
  };
  const arc = (from: number, to: number) => {
    const [x1, y1] = pt(from);
    const [x2, y2] = pt(to);
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  };
  const strips = ["#ba1a1a", "#d97b3f", "#c9a227", "#7aa653", "#006a63"];
  const scoreColor =
    score < 25 ? "#ba1a1a" : score < 45 ? "#b45309" : score <= 55 ? "#8a6d00" : score <= 75 ? "#4d7c0f" : "#006a63";
  return (
    <svg viewBox="0 0 200 106" className="w-full" role="img"
      aria-label={`${label} ${score.toFixed(2)}，${fearGreedZh(rating)}`}>
      {strips.map((color, i) => {
        const a = i * 20;
        const b = a + 20;
        const filledTo = Math.min(clamped, b - 0.8);
        return (
          <g key={a}>
            <path d={arc(a + 0.8, b - 0.8)} fill="none" stroke="#e5e0da" strokeWidth={16} strokeLinecap="butt" />
            {filledTo > a + 0.8 && (
              <path d={arc(a + 0.8, filledTo)} fill="none" stroke={color} strokeWidth={16} strokeLinecap="butt" />
            )}
          </g>
        );
      })}
      <text x={cx} y={cy - 16} fontSize={30} fontWeight={800} fill={scoreColor} textAnchor="middle"
        style={{ fontVariantNumeric: "tabular-nums" }}>
        {score.toFixed(2)}
      </text>
      <text x={cx} y={cy + 2} fontSize={12} fontWeight={700} fill="#57423c" textAnchor="middle">
        {fearGreedZh(rating)}
      </text>
      <text x={cx - r} y={cy + 15} fontSize={9.5} fill="#715952" textAnchor="middle">0 恐懼</text>
      <text x={cx + r} y={cy + 15} fontSize={9.5} fill="#715952" textAnchor="middle">100 貪婪</text>
    </svg>
  );
}

// Full-width historical trend line for the F&G right column.
function TrendSpark({ data }: { data: number[] }) {
  const W = 200;
  const H = 40;
  const pad = 3;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const coords = data.map((v, i) => [
    pad + (i / (data.length - 1)) * (W - pad * 2),
    pad + (1 - (v - min) / span) * (H - pad * 2),
  ] as const);
  const line = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const last = coords[coords.length - 1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="mt-0.5 h-9 w-full" role="img"
      aria-label={`Fear and Greed 歷史走勢，由 ${data[0]?.toFixed(1)} 至 ${data[data.length - 1]?.toFixed(1)}`}>
      <polygon points={`${pad},${H - pad} ${line} ${W - pad},${H - pad}`} fill="rgba(186,26,26,.10)" />
      <polyline points={line} fill="none" stroke="#ba1a1a" strokeWidth={1.6} vectorEffect="non-scaling-stroke" />
      {last && <circle cx={last[0]} cy={last[1]} r={2.4} fill="#ba1a1a" />}
    </svg>
  );
}

function SentimentCard({ meta, live }: { meta: Meta; live: Live }) {
  const { primary, replica, legacy } = meta.sentiment;
  // CNN side follows the manual refresh; Derived stays the snapshot replica.
  const cnn = live?.cnn ?? meta.sentiment.cnn;
  const cnnLive = Boolean(live?.cnn);
  const isFallback = primary.cnnUnavailable || primary.source !== "cnn";
  const [mode, setMode] = useState<"cnn" | "derived">(isFallback ? "derived" : "cnn");
  const hist = cnn.history90;
  const spark = hist.map((h) => h.score);
  const componentOrder = [
    "momentum",
    "strength",
    "breadth",
    "putCall",
    "vix",
    "junkBond",
    "safeHaven",
  ] as const;
  const validation = replica.validation90d;
  const score = mode === "cnn" ? cnn.score : replica.score;
  const rating = mode === "cnn" ? cnn.rating : replica.rating;
  return (
    <section className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5" aria-label="Fear and Greed 指數">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="flex items-center gap-2 font-bold">
          Fear &amp; Greed 指數
          <InfoButton title="Fear & Greed 說明">
            <p>預設主讀數係 CNN Fear &amp; Greed Index（{cnn.timestamp.slice(0, 10)}{cnnLive && live?.cnn ? `，已手動刷新 ${fmtRefreshedAt(live.cnn.fetchedAt)}` : "，快照值"}；掃描 asOf {meta.asOf}）。</p>
            <p>篩選快照 asOf {meta.asOf}，刷新更新情緒、指數與異動榜：撳頂部刷新掣先更新 CNN 讀數，唔會自動刷新。Derived 係我哋自己計嘅 Replica v4（asOf {replica.asOf} 快照，唔會跟刷新重計），鏡像 CNN 七分項方法、等權平均，只作 fallback／對照；CNN 不可用時會自動切換 Derived 做主讀數並標示原因{isFallback ? `（目前已切換：${primary.reason}）` : ""}。</p>
            <p>{replica.caveat}。Put/Call 原始比率取自 CNN payload，換算係我哋自己嘅。{(() => { const missing = componentOrder.filter((k) => replica.components[k]?.score === null || replica.components[k]?.score === undefined); return missing.length ? `今次掃描有 ${missing.length} 個分項無有效分數（${missing.map((k) => replica.components[k]?.label ?? k).join("、")}），Derived 為其餘 ${componentOrder.length - missing.length} 個分項等權平均，缺項喺對照表標示「待補」，唔以假數填充。` : ""; })()}</p>
            <p>90 日驗證（n={validation.n}）：相關 {validation.corr.toFixed(3)}、MAE {validation.mae.toFixed(2)}、bias {validation.bias > 0 ? "+" : ""}{validation.bias.toFixed(2)}。{validation.note}</p>
            <p>儀表五段等分（每段 20 分：0–20／20–40／40–60／60–80／80–100），顏色填到讀數為止、未到部分灰色；評級（極度恐懼／恐懼／中性／貪婪／極度貪婪）仍跟 CNN 界線 25／45／55／75。</p>
            <p>VIX 只喺下面大市概覽顯示，避免兩個讀數混淆。</p>
            <p>舊版已退役，僅作註腳：v3 {legacy.v3Score.toFixed(2)}、v2 {legacy.v2Score.toFixed(2)}、舊四項代理 {legacy.oldScore.toFixed(2)}（{fearGreedZh(legacy.oldRating)}）。</p>
          </InfoButton>
        </h2>
        <div className="ml-auto">
          <SegToggle
            label="切換 Fear and Greed 來源"
            value={mode}
            options={[
              ["cnn", "CNN"],
              ["derived", "Derived"],
            ]}
            onChange={setMode}
            optionLabel={(text) => `顯示 ${text} Fear and Greed`}
          />
        </div>
      </div>
      {isFallback && (
        <p className="mt-2 rounded-lg bg-[var(--accent-soft)] px-2.5 py-1.5 text-[12.5px] font-semibold text-[var(--accent)]">
          主讀數已切換 Derived（{primary.reason}）
        </p>
      )}
      <div className="mt-1.5 flex items-center gap-3">
        <div className="w-[46%] max-w-[240px] shrink-0">
          <Gauge
            score={score}
            rating={rating}
            label={mode === "cnn" ? "Fear and Greed" : "Derived Fear and Greed（自計 Replica v4）"}
          />
          <p className="text-center text-[11.5px] font-semibold text-[var(--dim)]">
            {mode === "cnn"
              ? `${cnn.timestamp.slice(0, 10)}${cnnLive ? " · 已刷新" : ""}`
              : `${replica.asOf} 快照`}
          </p>
        </div>
        <div className="min-w-0 flex-1">
          {spark.length > 1 && (
            <div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-[11.5px] text-[var(--faint)]">
                <span className="whitespace-nowrap font-semibold">
                  {spark.length} 日走勢{mode === "derived" ? "（對照）" : ""}
                </span>
                <span className="text-[10.5px] tabular-nums">
                  {hist[0]?.date.slice(5)} {spark[0]?.toFixed(1)} → {hist[hist.length - 1]?.date.slice(5)}{" "}
                  {spark[spark.length - 1]?.toFixed(1)}
                </span>
              </div>
              <TrendSpark data={spark} />
            </div>
          )}
          <dl className="mt-2 grid grid-cols-2 gap-1.5 text-sm tabular-nums lg:grid-cols-4" aria-label="Fear and Greed 變化">
            {(
              [
                ["前收", cnn.previousClose],
                ["一週前", cnn.previous1Week],
                ["一月前", cnn.previous1Month],
                ["一年前", cnn.previous1Year],
              ] as [string, number | null][]
            ).map(([label, v]) => {
              // Unknown stays unknown: CNN payload missing the field
              // renders 未知, never the current score as a flat delta.
              const delta = v === null ? null : cnn.score - v;
              return (
                <div key={label} className="rounded-lg bg-[var(--bg)] px-2 py-1.5">
                  <dt className="text-[11px] text-[var(--faint)]">{label}</dt>
                  <dd className="flex flex-wrap items-baseline gap-x-1.5">
                    {v === null || delta === null ? (
                      <span className="font-extrabold text-[var(--faint)]">未知</span>
                    ) : (
                      <>
                        <span className="font-extrabold">{v.toFixed(2)}</span>
                        <span className={`text-[11px] font-bold ${delta >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                          {delta >= 0 ? "+" : ""}
                          {delta.toFixed(2)}
                        </span>
                      </>
                    )}
                  </dd>
                </div>
              );
            })}
          </dl>
        </div>
      </div>
      {mode === "derived" && (
        <table className="mt-3 w-full text-sm tabular-nums" aria-label="Derived 與 CNN 七分項對照">
          <thead>
            <tr className="border-b border-[var(--border)] text-left text-[11.5px] text-[var(--faint)]">
              <th scope="col" className="py-1 pr-2 font-semibold">分項</th>
              <th scope="col" className="py-1 pr-2 text-right font-semibold">Derived</th>
              <th scope="col" className="py-1 pr-2 text-right font-semibold">CNN</th>
              <th scope="col" className="py-1 text-right font-semibold">差</th>
            </tr>
          </thead>
          <tbody>
            {componentOrder.map((key) => {
              const c = replica.components[key];
              if (!c) return null;
              return (
                <tr key={key} className="border-b border-[var(--border)] last:border-0">
                  <th scope="row" className="py-1.5 pr-2 text-left font-semibold" title={c.definition}>
                    {c.label}
                    {key === "putCall" && <span className="text-[var(--accent)]"> *</span>}
                  </th>
                  <td className="py-1.5 pr-2 text-right font-extrabold text-[var(--accent)]">
                    {c.score === null ? <span className="font-semibold text-[var(--faint)]">待補</span> : c.score.toFixed(1)}
                  </td>
                  <td className="py-1.5 pr-2 text-right">{c.cnnScore === null ? "—" : c.cnnScore.toFixed(1)}</td>
                  <td className={`py-1.5 text-right ${c.gapVsCnn !== null && c.gapVsCnn > 0 ? "text-[var(--green)]" : "text-[var(--red)]"}`}>
                    {c.gapVsCnn === null ? "—" : `${c.gapVsCnn > 0 ? "+" : ""}${c.gapVsCnn.toFixed(1)}`}
                  </td>
                </tr>
              );
            })}
            <tr className="font-extrabold">
              <th scope="row" className="py-1.5 pr-2 text-left">
                綜合（{componentOrder.filter((k) => replica.components[k]?.score !== null && replica.components[k]?.score !== undefined).length}/{componentOrder.length} 分項等權）
              </th>
              <td className="py-1.5 pr-2 text-right text-[var(--accent)]">{replica.score.toFixed(2)}</td>
              <td className="py-1.5 pr-2 text-right">{cnn.score.toFixed(2)}</td>
              <td className="py-1.5 text-right text-[var(--red)]">{(replica.score - cnn.score).toFixed(2)}</td>
            </tr>
          </tbody>
        </table>
      )}
    </section>
  );
}

type MoverRow = Meta["movers"]["topGainers"][number];
type RankRow = Meta["rankings"]["top10ByRs"][number];

// One unified display row for every Top 10 category in 異動監測： the six
// mover lists plus the rankings that used to sit on 總覽 (RS 最高 /
// Minervini 最接近樞紐 / 量比最高 / 行業中位 RS). Stock rows open the
// detail sheet; sector rows apply the sector filter.
interface RankDisplayRow {
  key: string;
  title: string;
  subtitle: string;
  metaLine: string;
  primary: string;
  primaryCls: string;
  close: number | null;
  stock: Stock | null;
  sector: string | null;
}

function MoversTab({
  meta,
  rows,
  live,
  category,
  onCategoryChange,
  onSelect,
  onSector,
  watchSet,
  onToggleWatch,
  watchPending,
}: {
  meta: Meta;
  rows: Stock[];
  live: Live;
  category: MoverCategory;
  onCategoryChange: (c: MoverCategory) => void;
  onSelect: (s: Stock) => void;
  onSector: (sector: string) => void;
  watchSet: Set<string>;
  onToggleWatch: (symbol: string, watched: boolean) => void;
  watchPending: boolean;
}) {
  const bySymbol = new Map(rows.map((r) => [r.symbol, r]));

  const moverRow = (
    r: MoverRow,
    primary: string,
    primaryCls: string,
  ): RankDisplayRow => ({
    key: r.symbol,
    title: r.symbol,
    subtitle: r.name,
    metaLine: `${r.indices.join("·")} · ${SECTOR_ZH[r.sector] ?? r.sector} · 日${signedPct(r.dayChangePct)} · 跳${signedPct(r.gapPct)} · 量${r.volumeRatio50 !== null ? `${r.volumeRatio50.toFixed(2)}×` : "—"}`,
    primary,
    primaryCls,
    close: r.close,
    stock: bySymbol.get(r.symbol) ?? null,
    sector: null,
  });

  const rankRow = (
    r: RankRow,
    primary: string,
    primaryCls: string,
    includeRs = true,
  ): RankDisplayRow => {
    const stock = bySymbol.get(r.symbol) ?? null;
    return {
      key: r.symbol,
      title: r.symbol,
      subtitle: r.name,
      metaLine: `${r.indices.join("·")} · ${SECTOR_ZH[r.sector] ?? r.sector}${includeRs ? ` · RS ${r.rs ?? "—"}` : ""} · 日${signedPct(stock?.dayChangePct)} · 量${r.volumeRatio50 !== null ? `${r.volumeRatio50.toFixed(2)}×` : "—"}`,
      primary,
      primaryCls,
      close: r.close,
      stock,
      sector: null,
    };
  };

  // Scope toggle for 升幅 / 跌幅 / 量： 全市場 = Yahoo live predefined
  // screener lists (day_gainers / day_losers / most_actives, fetched by
  // the manual refresh); 指數成份股 = pool-internal snapshot lists
  // (518-stock union, asOf snapshot). 成交量 (absolute shares) only
  // exists whole-market and 量比異動 (volume ÷ prior-50d average) only
  // exists for the pool, so those two categories pin the scope; the
  // toggle switches between them. Default scope follows availability:
  // 全市場 once refreshed, 指數成份股 before the first refresh.
  const liveMovers: LiveMovers = live?.movers ?? null;
  const [scopeChoice, setScopeChoice] = useState<"market" | "pool" | null>(null);
  const scope: "market" | "pool" =
    category === "volume"
      ? "market"
      : category === "volumeSurge"
        ? "pool"
        : (scopeChoice ?? (liveMovers ? "market" : "pool"));
  const onScopeChange = (s: "market" | "pool") => {
    setScopeChoice(s);
    if (s === "pool" && category === "volume") onCategoryChange("volumeSurge");
    if (s === "market" && category === "volumeSurge") onCategoryChange("volume");
  };
  const liveNoteFor = (key: MoverListKey) => moverListNote(liveMovers, key);
  const liveRow = (
    r: NonNullable<LiveMovers>["gainers"][number],
    primary: string,
    primaryCls: string,
  ): RankDisplayRow => ({
    key: r.symbol,
    title: r.symbol,
    subtitle: r.name,
    metaLine: `全市場 · 日${signedPct(r.dayChangePct)} · 成交量 ${fmtVolume(r.volume)}`,
    primary,
    primaryCls,
    close: r.close,
    stock: bySymbol.get(r.symbol) ?? null,
    sector: null,
  });

  const categories: {
    key: MoverCategory;
    label: string;
    note: string;
    rows: RankDisplayRow[];
  }[] = [
    {
      key: "gainers",
      label: "升幅",
      note:
        scope === "market"
          ? (liveNoteFor("gainers") ?? "全市場升幅榜尚未刷新：撳頂部刷新掣抓 Yahoo 即時榜")
          : `指數成份股按日漲跌幅排序（升幅最大）· ${meta.asOf} 快照`,
      rows:
        scope === "market"
          ? (liveMovers?.gainers ?? []).map((r) =>
              liveRow(r, signedPct(r.dayChangePct), "text-[var(--green)]"),
            )
          : meta.movers.topGainers.map((r) =>
              moverRow(r, signedPct(r.dayChangePct), "text-[var(--green)]"),
            ),
    },
    {
      key: "losers",
      label: "跌幅",
      note:
        scope === "market"
          ? (liveNoteFor("losers") ?? "全市場跌幅榜尚未刷新：撳頂部刷新掣抓 Yahoo 即時榜")
          : `指數成份股按日漲跌幅排序（跌幅最大）· ${meta.asOf} 快照`,
      rows:
        scope === "market"
          ? (liveMovers?.losers ?? []).map((r) =>
              liveRow(r, signedPct(r.dayChangePct), "text-[var(--red)]"),
            )
          : meta.movers.topLosers.map((r) =>
              moverRow(r, signedPct(r.dayChangePct), "text-[var(--red)]"),
            ),
    },
    {
      key: "volume",
      label: "成交量",
      note: liveNoteFor("volume")
        ? `成交量最高（絕對股數）· ${liveNoteFor("volume")}`
        : "成交量榜為 Yahoo 全市場即時榜，尚未刷新：撳頂部刷新掣抓取",
      rows: (liveMovers?.volume ?? []).map((r) =>
        liveRow(r, fmtVolume(r.volume), "text-[var(--accent)]"),
      ),
    },
    {
      key: "volumeSurge",
      label: "量比異動",
      note: `量比50最高（今日量 ÷ 此前 50 日均量）· 指數成份股 ${meta.asOf} 快照`,
      rows: meta.movers.volumeSurge.map((r) =>
        moverRow(
          r,
          r.volumeRatio50 !== null ? `${r.volumeRatio50.toFixed(2)}×` : "—",
          "text-[var(--accent)]",
        ),
      ),
    },
    {
      key: "gapUp",
      label: "高開",
      note: `按開市跳空排序（高開最多）· ${meta.asOf} 快照`,
      rows: meta.movers.gapUp.map((r) =>
        moverRow(r, signedPct(r.gapPct), "text-[var(--green)]"),
      ),
    },
    {
      key: "gapDown",
      label: "低開",
      note: `按開市跳空排序（低開最多）· ${meta.asOf} 快照`,
      rows: meta.movers.gapDown.map((r) =>
        moverRow(r, signedPct(r.gapPct), "text-[var(--red)]"),
      ),
    },
    {
      key: "nearPivot",
      label: "接近樞紐異動",
      note: `距 50 日樞紐最近且當日有明顯波動 · ${meta.asOf} 快照`,
      rows: meta.movers.nearPivotMovers.map((r) =>
        moverRow(
          r,
          r.distToPivotPct !== null ? signedPct(r.distToPivotPct) : "—",
          "text-[var(--accent)]",
        ),
      ),
    },
    {
      key: "rs",
      label: "RS 最高",
      note: `Muse RS 評級最高（518 檔合併池排名，非官方 IBD 評級）· ${meta.asOf} 快照`,
      rows: meta.rankings.top10ByRs.map((r) =>
        rankRow(r, `RS ${r.rs ?? "—"}`, "text-[var(--accent)]", false),
      ),
    },
    {
      key: "nearestPivot",
      label: "最接近樞紐",
      note: `Minervini 8/8 中距 50 日樞紐最近 · ${meta.asOf} 快照`,
      rows: meta.rankings.top10MinerviniNearestPivot.map((r) =>
        rankRow(
          r,
          r.distToPivotPct !== undefined && r.distToPivotPct !== null
            ? `${r.distToPivotPct >= 0 ? "+" : ""}${r.distToPivotPct.toFixed(2)}%`
            : "—",
          "text-[var(--accent)]",
        ),
      ),
    },
    {
      key: "volumeRatio",
      label: "量比最高",
      note: `按量比50排序（今日量 ÷ 此前 50 日均量，十大排行）· ${meta.asOf} 快照`,
      rows: meta.rankings.top10VolumeRatio.map((r) =>
        rankRow(
          r,
          r.volumeRatio50 !== null ? `${r.volumeRatio50.toFixed(2)}×` : "—",
          "text-[var(--accent)]",
        ),
      ),
    },
    {
      key: "sectorRs",
      label: "行業中位 RS",
      note: `GICS 行業中位 Muse RS 最高，點按套用行業篩選 · ${meta.asOf} 快照`,
      rows: meta.rankings.sectorStrength.slice(0, 10).map((r) => ({
        key: r.sector,
        title: SECTOR_ZH[r.sector] ?? r.sector,
        subtitle: r.sector,
        metaLine: `已排名 ${r.count} 檔 · Minervini 8/8 ${r.minerviniPass} 檔`,
        primary: `RS ${r.medianRs}`,
        primaryCls: "text-[var(--accent)]",
        close: null,
        stock: null,
        sector: r.sector,
      })),
    },
  ];

  const active = categories.find((c) => c.key === category) ?? categories[0];

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex items-center gap-2 text-lg font-extrabold">
          異動監測
          <InfoButton title="異動監測說明">
            <p>升幅／跌幅／量有「全市場｜指數成份股」toggle：全市場係 Yahoo 即時榜（day gainers／losers／most actives，撳頂部刷新掣抓取，可能有延遲，唔限於 518 檔掃描池，池外股份無詳情頁）；指數成份股係 518 檔合併池內 {meta.asOf} 快照排行。成交量（絕對股數）同量比異動（今日量 ÷ 此前 50 日均量）係兩個唔同 measure，分開兩個類別：成交量屬全市場，量比異動屬指數成份股，toggle 會跟住切換。</p>
            <p>其他類別維持 {meta.asOf} 快照（非即時）：日漲跌、跳空、振幅、成交金額覆蓋 {meta.movers.coverage["dayChangePct"] ?? meta.counts["universeSize"]}/{meta.counts["universeSize"]} 檔。下拉選單一次揀一類 Top 10：量比最高按量比50；高開／低開按開市跳空；接近樞紐異動按距 50 日樞紐最近且當日有明顯波動排序。</p>
            <p>RS 最高、最接近樞紐（Minervini 8/8）、量比最高與行業中位 RS 原本在總覽的十大排行，現整合到呢度；Muse RS 為 518 檔合併池排名，非官方 IBD 評級。</p>
            <p>排行只係描述快照當日狀態，非買入建議。點按任一檔查看詳情，☆ 加入／移除觀察名單；行業行點按套用行業篩選。</p>
          </InfoButton>
        </h2>
        <span className="rounded-full bg-white px-2.5 py-1 text-[12px] text-[var(--dim)] ring-1 ring-[var(--border)]">
          {liveMovers
            ? `全市場榜刷新 · ${moverTimesSummary(liveMovers)}`
            : `${meta.asOf} 快照 · 非即時`}
        </span>
      </div>

      {/* Scope toggle only where it applies （升幅/跌幅/成交量/量比異動）;
          other categories are pool snapshot only, labelled as such. */}
      <div className="flex min-h-9 items-center justify-between gap-2">
        {["gainers", "losers", "volume", "volumeSurge"].includes(category) ? (
          <>
            <SegToggle
              label="異動排行範圍"
              value={scope}
              options={[
                ["market", "全市場"],
                ["pool", "指數成份股"],
              ]}
              onChange={onScopeChange}
              optionLabel={(text) => `顯示${text}排行`}
            />
            <span className="min-w-0 truncate text-[12px] font-semibold text-[var(--dim)]">
              {scope === "market" ? "Yahoo 即時榜" : `518 檔 · ${meta.asOf} 快照`}
            </span>
          </>
        ) : (
          <span className="text-[12px] font-semibold text-[var(--dim)]">
            指數成份股快照類別 · 518 檔 · {meta.asOf}
          </span>
        )}
      </div>

      <div>
        <label htmlFor="mover-category" className="sr-only">
          選擇 Top 10 排行類別
        </label>
        <div className="relative">
          <select
            id="mover-category"
            aria-label="選擇 Top 10 排行類別"
            value={category}
            onChange={(e) => {
              const c = e.target.value as MoverCategory;
              if (c === "volume") setScopeChoice("market");
              if (c === "volumeSurge") setScopeChoice("pool");
              onCategoryChange(c);
            }}
            className="min-h-12 w-full appearance-none rounded-xl border border-[var(--border)] bg-white px-3.5 pr-11 text-[16px] font-extrabold text-[var(--text)] shadow-[0_2px_12px_rgba(120,31,0,.05)]"
          >
            {categories.map((c) => (
              <option key={c.key} value={c.key}>
                Top 10 {c.label}
              </option>
            ))}
          </select>
          <span
            aria-hidden
            className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-[14px] font-bold text-[var(--accent)]"
          >
            ▾
          </span>
        </div>
        {active && (
          <p className="mt-1.5 px-1 text-[12.5px] text-[var(--dim)]">{active.note}</p>
        )}
      </div>

      {active && (
        <section
          aria-label={`Top 10 ${active.label}`}
          className="rounded-[var(--radius)] border border-[var(--border)] bg-white px-3.5 py-1.5 shadow-[0_2px_12px_rgba(120,31,0,.05)]"
        >
          {active.rows.length === 0 && (
            <p className="py-6 text-center text-[13.5px] font-semibold text-[var(--dim)]">
              呢個榜目前無數據（全市場榜可能尚未成功刷新），撳頂部刷新掣抓 Yahoo 即時榜，或切換「指數成份股」睇快照排行。
            </p>
          )}
          <ol className="divide-y divide-[var(--border)]">
            {active.rows.map((r, i) => {
              const watched = r.stock ? watchSet.has(r.stock.symbol) : false;
              return (
                <li key={r.key} className="flex items-stretch gap-1">
                  <button
                    type="button"
                    aria-label={
                      r.sector
                        ? `篩選行業 ${r.title}，Top 10 ${active.label}第 ${i + 1}，${r.primary}`
                        : `查看 ${r.title} 詳情，Top 10 ${active.label}第 ${i + 1}，${r.primary}`
                    }
                    disabled={!r.stock && !r.sector}
                    onClick={() => {
                      if (r.stock) onSelect(r.stock);
                      else if (r.sector) onSector(r.sector);
                    }}
                    className="flex min-h-14 min-w-0 flex-1 items-center gap-2.5 py-2 text-left disabled:opacity-50"
                  >
                    <span className="w-6 shrink-0 text-center font-mono text-[13px] font-bold tabular-nums text-[var(--faint)]">
                      {i + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15.5px] font-extrabold leading-tight">
                        {r.title}
                      </span>
                      <span className="block truncate text-[12px] text-[var(--dim)]">
                        {r.subtitle}
                      </span>
                      <span className="block text-[11.5px] leading-snug tabular-nums text-[var(--faint)]">
                        {r.metaLine}
                      </span>
                    </span>
                    <span className="shrink-0 text-right">
                      <span
                        className={`block text-[16px] font-extrabold tabular-nums ${r.primaryCls}`}
                      >
                        {r.primary}
                      </span>
                      {r.close !== null && (
                        <span className="block font-mono text-[12px] tabular-nums text-[var(--dim)]">
                          {fmt(r.close)}
                        </span>
                      )}
                    </span>
                  </button>
                  {r.stock && (
                    <button
                      type="button"
                      aria-label={
                        watched
                          ? `移除觀察 ${r.stock.symbol}`
                          : `加入觀察 ${r.stock.symbol}`
                      }
                      aria-pressed={watched}
                      disabled={watchPending}
                      onClick={() =>
                        r.stock && onToggleWatch(r.stock.symbol, !watched)
                      }
                      className={`min-w-10 shrink-0 self-center rounded-full text-[17px] leading-none ${
                        watched ? "text-[var(--accent)]" : "text-[var(--faint)]"
                      }`}
                    >
                      {watched ? "★" : "☆"}
                    </button>
                  )}
                </li>
              );
            })}
          </ol>
        </section>
      )}
    </div>
  );
}

/* ---- Stitch-reference dashboard cards (real snapshot data only) ---- */

function HeaderSelector({
  label,
  current,
  options,
}: {
  label: string;
  current: string;
  options: { label: string; current?: boolean; disabledNote?: string }[];
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [open]);
  return (
    <div className="relative">
      <button
        type="button"
        aria-label={`${label}：${current}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="inline-flex min-h-9 items-center gap-1 rounded-full border border-[var(--border)] bg-white px-2.5 text-[12px] font-bold"
      >
        {current}
        <span aria-hidden className="text-[10px] text-[var(--faint)]">▾</span>
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />
          <div
            role="listbox"
            aria-label={`選擇${label}`}
            className="absolute right-0 z-50 mt-1.5 w-36 overflow-hidden rounded-xl border border-[var(--border)] bg-white py-1 shadow-xl"
          >
            {options.map((o) => (
              <button
                key={o.label}
                type="button"
                role="option"
                aria-selected={Boolean(o.current)}
                disabled={Boolean(o.disabledNote)}
                aria-label={o.disabledNote ? `${o.label}（${o.disabledNote}）` : o.label}
                onClick={() => setOpen(false)}
                className={`flex w-full items-center justify-between px-3 py-1.5 text-left text-[13px] ${
                  o.current
                    ? "font-extrabold text-[var(--accent)]"
                    : o.disabledNote
                      ? "cursor-not-allowed text-[var(--faint)]"
                      : "font-semibold"
                }`}
              >
                {o.label}
                {o.disabledNote && (
                  <span className="rounded-full bg-[var(--grey-bg)] px-1.5 py-0.5 text-[10px] font-bold">
                    {o.disabledNote}
                  </span>
                )}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function NavIcon({ tab, active }: { tab: Tab; active: boolean }) {
  const stroke = active ? "var(--accent)" : "var(--dim)";
  const common = {
    width: 20,
    height: 20,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke,
    strokeWidth: 2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };
  if (tab === "overview")
    return (
      <svg {...common}>
        <rect x="3" y="3" width="8" height="8" rx="1.5" fill={active ? stroke : "none"} />
        <rect x="13" y="3" width="8" height="8" rx="1.5" />
        <rect x="3" y="13" width="8" height="8" rx="1.5" />
        <rect x="13" y="13" width="8" height="8" rx="1.5" fill={active ? stroke : "none"} />
      </svg>
    );
  if (tab === "movers")
    return (
      <svg {...common}>
        <path d="M13 2 4.5 13.5H11L9.5 22 19 10h-6.5L13 2z" fill={active ? stroke : "none"} />
      </svg>
    );
  if (tab === "screen")
    return (
      <svg {...common}>
        <path d="M3 5h18l-7 8v5.5L10 21v-8L3 5z" fill={active ? stroke : "none"} />
      </svg>
    );
  return (
    <svg {...common}>
      <path d="M6 3h12v18l-6-4.5L6 21V3z" fill={active ? stroke : "none"} />
    </svg>
  );
}

function DashCard({
  title,
  right,
  children,
  ariaLabel,
}: {
  title: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  ariaLabel: string;
}) {
  return (
    <section
      aria-label={ariaLabel}
      className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5 shadow-[0_2px_12px_rgba(120,31,0,.05)]"
    >
      <div className="mb-3 flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <h2 className="flex items-center gap-1.5 text-[17px] font-extrabold">{title}</h2>
        {right && <div className="ml-auto flex items-center gap-2">{right}</div>}
      </div>
      {children}
    </section>
  );
}

// The one segmented toggle for the whole overview (F&G CNN|Derived,
// movers Gainer|Loser|Volume, RS Market|GICS): identical height, padding,
// font size, pill radius and active/inactive colours everywhere.
function SegToggle<T extends string>({
  label,
  value,
  options,
  onChange,
  optionLabel,
}: {
  label: string;
  value: T;
  options: [T, string][];
  onChange: (v: T) => void;
  optionLabel?: (text: string) => string;
}) {
  return (
    <div
      className="flex rounded-full bg-[var(--surface-container)] p-1"
      role="group"
      aria-label={label}
    >
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          aria-label={optionLabel ? optionLabel(text) : `${label}：${text}`}
          aria-pressed={value === key}
          onClick={() => onChange(key)}
          className={`min-h-9 rounded-full px-3 text-[12.5px] font-extrabold leading-none ${
            value === key ? "bg-[var(--accent)] text-white" : "text-[var(--dim)]"
          }`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function IndicesCard({ meta, live }: { meta: Meta; live: Live }) {
  const indices = live?.indices ?? meta.indices;
  const indicesLive = Boolean(live?.indices);
  // Each index carries its own success time; show the latest of those, not
  // the overall refresh time, so a stale quote never looks freshly fetched.
  const indicesFetchedAt = live?.indices
    ?.map((i) => i.fetchedAt)
    .filter((t): t is string => Boolean(t))
    .sort()
    .at(-1);
  const byKey = new Map(indices.map((i) => [i.key, i]));
  const large = ["SPX", "NASDAQ"].map((k) => byKey.get(k)).filter(Boolean);
  const small = ["DJI", "VIX", "DXY"].map((k) => byKey.get(k)).filter(Boolean);
  const first = indices[0];
  return (
    <DashCard
      ariaLabel="大市概覽"
      title={
        <>
          大市概覽
          <InfoButton title="大市概覽說明">
            {indicesLive ? (
              <p>
                指數已手動刷新（{first?.date}，{fmtRefreshedAt(indicesFetchedAt ?? live?.refreshedAt ?? "")} 更新，來源：
                {first?.source ?? "Yahoo Finance chart API"}，可能有延遲）。篩選快照 asOf {meta.asOf}
                ，刷新更新情緒、指數與異動升幅／跌幅／成交量榜，篩選／其他異動／RS／行業數據維持快照。
              </p>
            ) : (
              <p>
                指數為收市快照（來源：{first?.source ?? "—"}），非即時報價；各指數日期見每格下方，個別指數可能早於掃描
                asOf {meta.asOf}。撳頂部刷新掣可手動更新指數與 CNN 情緒；篩選數據維持快照。
              </p>
            )}
            <p>S&amp;P 500／NASDAQ 顯示 20 日走勢；VIX 上升代表波幅擴大（紅色只表示數值上升方向，不代表利好）。</p>
          </InfoButton>
        </>
      }
      right={
        <span className="text-[12px] font-semibold text-[var(--dim)]">
          {indicesLive ? `已刷新 · ${first?.date ?? ""}` : "主要指數與波幅"}
        </span>
      }
    >
      <div className="grid grid-cols-2 gap-2">
        {large.map(
          (idx) =>
            idx && (
              <div key={idx.key} className="min-w-0 rounded-xl bg-[var(--surface-low)] p-3">
                <div className="flex items-start justify-between gap-1">
                  <span className="text-[13px] font-bold">{idx.name}</span>
                  <Sparkline data={idx.spark20} width={52} height={20} />
                </div>
                <div className="mt-0.5 truncate font-mono text-[19px] font-bold tabular-nums">
                  {fmt(idx.close)}
                </div>
                <div
                  className={`font-mono text-[12px] font-bold tabular-nums ${
                    idx.dayChangePct >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"
                  }`}
                >
                  {idx.dayChange >= 0 ? "+" : ""}
                  {fmt(idx.dayChange)} ({signedPct(idx.dayChangePct)})
                </div>
                <div className="font-mono text-[10.5px] tabular-nums text-[var(--faint)]">{idx.date}</div>
              </div>
            ),
        )}
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        {small.map(
          (idx) =>
            idx && (
              <div key={idx.key} className="min-w-0 rounded-xl bg-[var(--surface-low)] p-2.5">
                <div className="text-[11.5px] font-bold text-[var(--dim)]">{idx.key}</div>
                <div className="truncate font-mono text-[15px] font-bold tabular-nums">
                  {fmt(idx.close, idx.key === "DJI" ? 0 : 2)}
                </div>
                <div
                  className={`font-mono text-[11.5px] font-bold tabular-nums ${
                    idx.dayChangePct >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"
                  }`}
                >
                  {signedPct(idx.dayChangePct)}
                </div>
                <div className="font-mono text-[10.5px] tabular-nums text-[var(--faint)]">{idx.date.slice(5)}</div>
              </div>
            ),
        )}
      </div>
    </DashCard>
  );
}


// Market volatility (v2.1): Cboe VIX9D/VIX/VIX3M official daily closes,
// descriptive only. Three tenor tiles with magnitude bars + front/back
// slope text (no 3-point line chart: three tenors are not a time series).
// Slopes use the latest common observation date; tiles show each
// series' own latest date. Never an input to stock ranking/scoring.
function VolatilityCard({ volatility }: { volatility: Volatility | null }) {
  const pts = volatility?.points ?? null;
  const slopeText = (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)} 點`;
  const describe = () => {
    if (!pts || volatility?.frontSlope === null || volatility?.frontSlope === undefined
      || volatility?.backSlope === null || volatility?.backSlope === undefined) return null;
    const front = volatility.frontSlope;
    const back = volatility.backSlope;
    const frontPart = front > 0.05
      ? `短期（9日）隱含波幅高過一個月 ${slopeText(front)}`
      : front < -0.05
        ? `短期（9日）隱含波幅低過一個月 ${slopeText(front)}`
        : "短期（9日）與一個月隱含波幅相若";
    const backPart = back > 0.05
      ? `三個月高過一個月 ${slopeText(back)}`
      : back < -0.05
        ? `三個月低過一個月 ${slopeText(back)}`
        : "三個月與一個月相若";
    return `${frontPart}；${backPart}。`;
  };
  const maxClose = volatility
    ? Math.max(...volatility.series.map((sr) => sr.latestClose), 1)
    : 1;
  // Per-tile difference vs VIX on the common date (front/back slope).
  const diffVsVix = (code: string): string | null => {
    if (!pts || !volatility) return null;
    if (code === "VIX") return "基準（約30日）";
    if (code === "VIX9D") return `共同日比 VIX ${slopeText(volatility.frontSlope)}`;
    if (code === "VIX3M") return `共同日比 VIX ${slopeText(volatility.backSlope)}`;
    return null;
  };
  return (
    <DashCard
      ariaLabel="大市波幅：VIX9D、VIX、VIX3M 期權隱含波幅"
      title={
        <>
          大市波幅（期權隱含波幅）
          <InfoButton title="大市波幅說明">
            <p>VIX9D（9日）、VIX（約30日）、VIX3M（約3個月）係 Cboe 由 SPX 期權推導嘅大市隱含波幅指數收市值，來源為 Cboe 官方歷史日線下載。佢哋描述市場點定價波幅，唔係升跌預測，亦唔係 VIX 期貨期限曲線，更加唔係個股期權鏈。</p>
            <p>三格係三個期限，唔係時間走勢；橫條長度按數值大小比例。期限差只用三條序列嘅共同收市日{volatility?.commonDate ? `（今次 ${volatility.commonDate}）` : ""}計算，唔拼接唔同日期、唔填補缺值；個別格可顯示較新日期。大市波幅唔入個股排名或評分。</p>
            <p>{volatility?.mode === "live"
              ? `已手動刷新，取得時間 ${fmtRefreshedAt(volatility.fetchedAt)}。`
              : "目前顯示內嵌快照，撳頂部刷新掣可手動更新至最新 Cboe 日線。"}</p>
          </InfoButton>
        </>
      }
      right={
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          {volatility
            ? volatility.mode === "live" ? "Cboe 日線 · 已刷新" : "Cboe 日線 · 快照"
            : "載入中"}
        </span>
      }
    >
      <p className="mb-2.5 text-[12.5px] leading-snug text-[var(--dim)]">
        三個期限分開睇：<b className="text-[var(--text)]">VIX9D 9日</b> ·{" "}
        <b className="text-[var(--text)]">VIX 約30日</b> ·{" "}
        <b className="text-[var(--text)]">VIX3M 約3個月</b>
        。橫條越長，嗰個期限嘅隱含波幅越高；唔係走勢圖。
      </p>
      {!volatility ? (
        <p className="py-3 text-center text-sm text-[var(--dim)]">
          大市波幅載入中…如長時間未顯示，撳頂部刷新掣手動更新。
        </p>
      ) : (
        <>
          <div className="grid grid-cols-3 gap-2">
            {volatility.series.map((sr) => (
              <div key={sr.code} className="min-w-0 rounded-xl bg-[var(--surface-low)] p-2.5">
                <div className="text-[11.5px] font-extrabold leading-tight">
                  {sr.label}
                  <span className="ml-1 font-bold text-[var(--dim)]">{sr.tenor}</span>
                </div>
                <div className="truncate font-mono text-[22px] font-bold leading-tight tabular-nums">
                  {fmt(sr.latestClose)}
                </div>
                <div
                  className="mt-1.5 h-2 overflow-hidden rounded-full bg-[var(--border)]"
                  role="img"
                  aria-label={`${sr.label} ${sr.tenor} 隱含波幅 ${fmt(sr.latestClose)} 點`}
                >
                  <div
                    className={`h-full rounded-full ${sr.code === "VIX" ? "bg-[var(--accent)]" : "bg-[var(--accent-container)] opacity-70"}`}
                    style={{ width: `${Math.max(8, (sr.latestClose / maxClose) * 100)}%` }}
                  />
                </div>
                <div className="mt-1.5 text-[11px] font-semibold leading-tight tabular-nums text-[var(--dim)]">
                  {diffVsVix(sr.code) ?? "—"}
                </div>
                <div className="font-mono text-[10.5px] tabular-nums text-[var(--faint)]">
                  {sr.latestDate}
                </div>
              </div>
            ))}
          </div>
          {pts && volatility.commonDate ? (
            <div className="mt-2 rounded-xl bg-[var(--surface-low)] px-3 py-2.5">
              <p className="text-[12px] font-bold text-[var(--dim)]">
                期限差（共同收市日 {volatility.commonDate}，唔混日期）
              </p>
              <div className="mt-1.5 grid grid-cols-2 gap-2 tabular-nums">
                <div className="rounded-lg bg-white px-2.5 py-2">
                  <div className="text-[11.5px] font-bold text-[var(--dim)]">前段差 VIX9D − VIX</div>
                  <div className="font-mono text-[18px] font-bold leading-tight">
                    {slopeText(volatility.frontSlope)}
                  </div>
                </div>
                <div className="rounded-lg bg-white px-2.5 py-2">
                  <div className="text-[11.5px] font-bold text-[var(--dim)]">後段差 VIX3M − VIX</div>
                  <div className="font-mono text-[18px] font-bold leading-tight">
                    {slopeText(volatility.backSlope)}
                  </div>
                </div>
              </div>
              <p className="mt-1.5 text-[12.5px] leading-snug text-[var(--dim)]">{describe()}</p>
            </div>
          ) : (
            <p className="mt-2 rounded-xl bg-[var(--surface-low)] px-3 py-2 text-[12.5px] text-[var(--dim)]">
              三條序列暫無共同收市日，期限差不顯示（不拼接不同日期）。
            </p>
          )}
          <p className="mt-2 text-[11px] tabular-nums text-[var(--faint)]">
            來源：{volatility.source} · {volatility.mode === "live" ? "取得" : "快照取得"} {fmtRefreshedAt(volatility.fetchedAt)} · 描述性指標，非方向訊號 · 個股期權鏈狀態見頁底「數據功能狀態」
          </p>
        </>
      )}
    </DashCard>
  );
}

// Capability / health badges (v2.1): each data domain states its mode
// (snapshot / refreshed / disabled) and provenance time separately, so
// one source failing never masquerades as another being fresh.
function CapabilityBadges({
  meta, live, volatility, iPool,
}: { meta: Meta; live: Live; volatility: Volatility | null; iPool: ICounts }) {
  const caps: { name: string; mode: string; detail: string; tone: string }[] = [
    {
      name: "個股篩選", mode: "快照",
      detail: `asOf ${meta.asOf} · ${meta.universeDetail.unionCount} 檔`,
      tone: "bg-[var(--grey-bg)] text-[var(--dim)]",
    },
    {
      name: "情緒／指數", mode: live?.cnn || live?.indices ? "已刷新" : "快照",
      detail: live ? `取得 ${fmtRefreshedAt(live.refreshedAt)}` : `asOf ${meta.asOf}`,
      tone: live?.cnn || live?.indices
        ? "bg-[var(--green-bg)] text-[var(--green)]"
        : "bg-[var(--grey-bg)] text-[var(--dim)]",
    },
    {
      name: "大市波幅", mode: volatility?.mode === "live" ? "已刷新" : "快照",
      detail: volatility
        ? `共同日 ${volatility.commonDate ?? "—"} · 取得 ${fmtRefreshedAt(volatility.fetchedAt)}`
        : "載入中",
      tone: volatility?.mode === "live"
        ? "bg-[var(--green-bg)] text-[var(--green)]"
        : "bg-[var(--grey-bg)] text-[var(--dim)]",
    },
    {
      name: "異動榜", mode: live?.movers ? "已刷新" : "快照",
      detail: live?.movers
        ? `Yahoo 全市場 · ${moverTimesSummary(live.movers)}`
        : "指數成份股快照",
      tone: live?.movers
        ? "bg-[var(--green-bg)] text-[var(--green)]"
        : "bg-[var(--grey-bg)] text-[var(--dim)]",
    },
    {
      name: "形態前向記錄", mode: "記錄中",
      detail: `${meta.patternEvents.totalEvents} 個唯一 VCP setup（累計，唔係今次活躍數；候選 ${countByCanonicalPatState(meta.patternEvents.byState, "candidate")} 個 · 弱量 ${countByCanonicalPatState(meta.patternEvents.byState, "weak_breakout")} 個 · 確認 ${countByCanonicalPatState(meta.patternEvents.byState, "confirmed")} 個，重複 ${meta.patternEvents.duplicatesMerged} 條已合併）· firstSeen 最早 ${meta.patternEvents.firstSeenEarliest} 保留 · 滿 20 日成熟 ${meta.patternEvents.paperMatured20d}`,
      tone: "bg-[var(--green-bg)] text-[var(--green)]",
    },
    {
      name: "Engine release", mode: "已 cutover",
      detail: `${meta.release.releaseId} · asOf ${meta.release.asOf} · 覆蓋 ${meta.release.coverageActual}/${meta.release.coverageExpected} · pinned 13F 廣度 擴闊 ${meta.release.broadeningPass}／未擴闊 ${meta.release.broadeningFail}／unknown ${meta.release.broadeningUnknown} · Form 4 unknown ${meta.release.form4Unknown}（覆蓋未完整）· release 對照一致`,
      tone: "bg-[var(--green-bg)] text-[var(--green)]",
    },
    {
      name: "基本面／Form 4／機構持股", mode: "已啟用",
      detail: `SEC EDGAR 基本面逐檔懶載入（快取 7 日）· Form 4 內部人代理（非機構持倉）· 機構持股 Python 全市場 13F primary（${fmt(meta.institutional.aggregateCusips, 0)} CUSIP、panel ${fmt(meta.institutional.comparablePanelManagers, 0)}、2026Q2→Q3）· 正式 I（I v1 enforced）ledger ${meta.institutional.iShadow.pass}/${meta.institutional.iShadow.fail}/${meta.institutional.iShadow.unknown}（通過／未通過／未知；現池 ${iPool.pass}/${iPool.fail}/${iPool.unknown}）· Yahoo scheduler-only fallback，UI 唔觸發 fetch · operator 決定 enforced，promotion gate 未過（1/2、0/2）`,
      tone: "bg-[var(--green-bg)] text-[var(--green)]",
    },
    {
      name: "個股期權鏈", mode: "已停用",
      detail: "無授權供應商，不掃描個股期權；只有上方大市波幅指數（VIX9D／VIX／VIX3M）",
      tone: "bg-[var(--red-bg)] text-[var(--red)]",
    },
  ];
  return (
    <ul className="w-full space-y-1.5" aria-label="數據功能狀態：邊啲開咗、邊啲停咗">
      {caps.map((c) => (
        <li key={c.name}
          className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-xl bg-[var(--surface-low)] px-3 py-2 tabular-nums">
          <b className="text-[13.5px]">{c.name}</b>
          <span className={`rounded-full px-2 py-0.5 text-[11.5px] font-extrabold ${c.tone}`}>
            {c.mode}
          </span>
          <span className="min-w-0 text-[12.5px] text-[var(--dim)]">{c.detail}</span>
        </li>
      ))}
    </ul>
  );
}

const STATE4_CLS: Record<CondState4, string> = {
  pass: "bg-[var(--green-bg)] text-[var(--green)]",
  fail: "bg-[var(--red-bg)] text-[var(--red)]",
  unknown: "bg-[var(--grey-bg)] text-[var(--dim)]",
  na: "bg-[var(--grey-bg)] text-[var(--faint)]",
};

// Why-matched drawer: per-condition state / observed / threshold for one
// result under the current condition set (snapshot asOf provenance).
function WhyMatchedDrawer({
  stock: s, conds, asOf, onClose,
}: { stock: Stock; conds: CondState; asOf: string; onClose: () => void }) {
  const rows = whyMatched(s, conds);
  return (
    <Modal label={`${s.symbol} 為何命中`} onClose={onClose}>
      <div className="absolute inset-x-0 bottom-0 mx-auto max-h-[82dvh] max-w-lg overflow-y-auto rounded-t-2xl bg-white p-4 pb-safe shadow-2xl sm:inset-x-4 sm:bottom-6 sm:rounded-2xl">
        <div className="flex items-start justify-between gap-3">
          <h3 className="font-extrabold">
            {s.symbol} 為何命中
            <span className="ml-2 text-[12px] font-semibold tabular-nums text-[var(--dim)]">
              快照 asOf {asOf} · {rows.length} 項條件
            </span>
          </h3>
          <button type="button" aria-label="關閉為何命中" onClick={onClose}
            className="min-h-9 min-w-9 shrink-0 rounded-full border border-[var(--border)]">
            ✕
          </button>
        </div>
        {rows.length === 0 ? (
          <p className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5 text-[13px] leading-relaxed text-[var(--dim)]">
            目前未加任何篩選條件，所以冇逐項命中可睇。去「篩選工具」上方預設／自訂加條件後，呢度會逐項列通過／不符合／待補／不適用、觀察值同門檻。
          </p>
        ) : null}
        <ul className="mt-3 space-y-2">
          {rows.map((r) => (
            <li key={r.id} className="rounded-xl bg-[var(--surface-low)] px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-extrabold ${STATE4_CLS[r.state]}`}>
                  {COND_STATE4_ZH[r.state]}
                </span>
                <b className="min-w-0 text-[13.5px]">{r.label}</b>
                <span className="ml-auto text-[11px] text-[var(--faint)]">
                  {r.source === "manual" ? "手動設定" : r.source}
                </span>
              </div>
              <p className="mt-1 text-[12.5px] tabular-nums text-[var(--dim)]">
                觀察值 <b className="text-[var(--text)]">{r.observed}</b>
                {" · 門檻 "}<b className="text-[var(--text)]">{r.threshold}</b>
              </p>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-[12px] leading-relaxed text-[var(--dim)]">
          待補＝缺數據、不適用＝無此結構，兩者都唔當通過。觀察值來自篩選快照（asOf {asOf}），非即時報價；條件命中只係結構篩選，唔係買入建議。
        </p>
      </div>
    </Modal>
  );
}


// Phase 5: what changed since the previous scan (embedded
// changes-data.json via meta.changes) + watchlist added-since.
// Descriptive transitions only; CAN SLIM letters are scan-time
// embedded values (I unknown in both scans, enforced I not diffed).
function ChangesCard({
  meta, watchEntries, onSelect, rows, signals,
}: {
  meta: Meta;
  watchEntries: { symbol: string; addedAt: string }[];
  rows: Stock[];
  signals: ProjectedSignal[];
  onSelect: (s: Stock) => void;
}) {
  const c = meta.changes;
  // Current-side pattern counts from the one signal list; prev side
  // is the embedded summary (prev rows are not in the payload).
  const proj = useMemo(() => projectChanges(c, signals), [c, signals]);
  const [open, setOpen] = useState(false);
  const bySymbol = useMemo(
    () => new Map(rows.map((r) => [r.symbol, r])), [rows]);
  const addedSincePrev = watchEntries.filter(
    (e) => e.addedAt.slice(0, 10) > c.prevAsOf);
  const symBtn = (sym: string) => {
    const s = bySymbol.get(sym);
    return s ? (
      <button key={sym} type="button" aria-label={`查看 ${sym} 詳情`}
        onClick={() => onSelect(s)}
        className="rounded-full bg-[var(--surface-low)] px-2 py-0.5 font-mono text-[11.5px] font-bold text-[var(--accent)]">
        {sym}
      </button>
    ) : (
      <span key={sym} className="rounded-full bg-[var(--surface-low)] px-2 py-0.5 font-mono text-[11.5px] font-bold text-[var(--dim)]">
        {sym}
      </span>
    );
  };
  const row = (label: string, syms: string[]) =>
    syms.length > 0 ? (
      <p className="flex flex-wrap items-center gap-1.5 text-[12.5px]">
        <span className="font-bold">{label}（{syms.length} 檔）</span>
        {syms.map(symBtn)}
      </p>
    ) : null;
  return (
    <section className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-4"
      aria-label="自上次掃描變化">
      <h2 className="flex flex-wrap items-center gap-2 font-bold">
        自上次掃描變化
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          {c.prevAsOf} → {c.currAsOf} · 描述性
        </span>
        <InfoButton title="自上次掃描變化說明">
          <p>比較今次掃描（{c.currAsOf}）同上次掃描（{c.prevAsOf}）嘅嵌入快照：成分出入、Minervini 8/8 出入、VCP／杯柄活躍出入、圖表主形態轉換、CAN SLIM 字母轉換同 RS 大幅移動。只係狀態轉換記錄，唔係訊號或建議。</p>
          <p>CAN SLIM 字母係掃描時嵌入值（兩次 I 都係 unknown；enforced I 係面板覆寫，唔喺度 diff）。成分出入係指數成分變動，唔係形態訊號。</p>
          <p>觀察名單只記錄加入時間（addedAt）；移除未有事件記錄（需要 builder migration 先加到事件表），所以呢度只顯示「自上次掃描後加入」，唔會顯示移除。</p>
        </InfoButton>
      </h2>
      <dl className="mt-3 grid grid-cols-2 gap-2 text-center tabular-nums sm:grid-cols-4">
        {([
          [`${c.summary.minervini8Prev} → ${c.summary.minervini8Curr} 檔`, "Minervini 8/8"],
          [`${proj.patActive.prev} → ${formatCount(proj.patActive.curr)}`, proj.patActive.label],
          [`${proj.chartCandidate.prev} → ${formatCount(proj.chartCandidate.curr)}`, proj.chartCandidate.label],
          [`${proj.chartConfirmed.prev} → ${formatCount(proj.chartConfirmed.curr)}`, proj.chartConfirmed.label],
        ] as [string, string][]).map(([n, label]) => (
          <div key={label} className="rounded-xl bg-[var(--bg)] px-2 py-2">
            <dd className="text-[15px] font-extrabold">{n}</dd>
            <dt className="text-[11px] leading-tight text-[var(--dim)]">{label}</dt>
          </div>
        ))}
      </dl>
      <div className="mt-3 space-y-1.5">
        {row("成分新入", c.universeAdded)}
        {row("成分移出", c.universeRemoved)}
        {row("新入 Minervini 8/8", c.minervini8Entered)}
        {row("離開 Minervini 8/8", c.minervini8Left)}
        {row("新入形態活躍", c.patActiveEntered)}
        {row("離開形態活躍", c.patActiveLeft)}
        {row(`自 ${c.prevAsOf} 後加入觀察名單`,
          addedSincePrev.map((e) => e.symbol))}
      </div>
      <button type="button" aria-expanded={open}
        aria-label={`展開轉換明細：形態 ${formatCount(proj.patTransitions)}、圖表 ${formatCount(proj.chartTransitions)}、CAN SLIM ${formatCount(proj.canSlimTransitions)}`}
        onClick={() => setOpen(!open)}
        className="mt-3 min-h-9 rounded-full border border-[var(--border)] bg-white px-3.5 text-[12.5px] font-bold text-[var(--accent)]">
        轉換明細（VCP／杯柄 {formatCount(proj.patTransitions)} · 圖表主形態 {formatCount(proj.chartTransitions)} · CAN SLIM 字母 {formatCount(proj.canSlimTransitions)}）{open ? " ▴" : " ▾"}
      </button>
      {open && (
        <div className="mt-2.5 space-y-2.5 text-[12.5px] leading-relaxed">
          <p>
            <b>RS 大幅移動（首 {c.rsMovers.length}）：</b>
            {c.rsMovers.map((m) =>
              `${m.symbol} ${m.from}→${m.to}（${m.delta >= 0 ? "+" : ""}${m.delta}）`,
            ).join("、")}
          </p>
          <p>
            <b>CAN SLIM 字母轉換：</b>
            {Object.entries(c.canSlimTransitions)
              .filter(([, v]) => v.length > 0)
              .map(([k, v]) =>
                `${k} ${v.length} 檔（${v.map((x) => `${x.symbol} ${x.from}→${x.to}`).join("、")}）`,
              ).join("；") || "無"}
          </p>
          <p>
            <b>VCP／杯柄狀態轉換（{formatCount(proj.patTransitions)}）：</b>
            {c.patTransitions.map((x) =>
              `${x.symbol} ${x.from[0] ?? "無"}/${patStateZh(x.from[1])}→${x.to[0] ?? "無"}/${patStateZh(x.to[1])}`,
            ).join("、")}
          </p>
          <p>
            <b>圖表主形態轉換（{formatCount(proj.chartTransitions)}）：</b>
            {c.chartTransitions.slice(0, 40).map((x) =>
              `${x.symbol} ${x.from ? x.from.join("/") : "無"}→${x.to ? x.to.join("/") : "無"}`,
            ).join("、")}
            {c.chartTransitions.length > 40 &&
              ` …（另 ${c.chartTransitions.length - 40} 檔未列）`}
          </p>
        </div>
      )}
    </section>
  );
}

function QuickScreenerCard({
  meta,
  stats,
  watchCount,
  iPoolPass,
  onShortcut,
  onWatch,
}: {
  meta: Meta;
  stats: { minervini: number; canSlim: number; vcpCand: number; vcpActive: number; cupCand: number; near: number; cross: number; total: number };
  watchCount: number;
  iPoolPass: number;
  onShortcut: (kind: OverviewShortcut) => void;
  onWatch: () => void;
}) {
  const q = meta.quickScreener;
  const tile =
    "rounded-xl border border-[var(--border)] bg-[var(--surface-low)] p-3 text-left";
  return (
    <DashCard
      ariaLabel="快速篩選"
      title={
        <>
          快速篩選
          <InfoButton title="快速篩選說明">
            <p>數字為 {meta.asOf} 真掃描計數，點按即套用到篩選工具。</p>
            <p>
              CAN SLIM 完整通過 {q.canSlimEvaluableCompletePass} 檔：{q.canSlimLabel}；M 市場代理全池未通過，正式 I 未知 {meta.unknownCounts["I"]} 檔、N（{meta.unknownCounts["N"]} 檔）待補證據——待補 ≠ 不符合。I 已 enforced（operator 決定，promotion gate 未過），現池通過 {iPoolPass} 檔可喺篩選工具用「I 機構支持」另行篩選。
            </p>
            <p>波動收縮（VCP）／杯柄候選參數未經回測驗證，候選非買入建議。自選篩選為你的觀察名單檔數。</p>
            <p>
              接近樞紐（距50日樞紐 −3%~0%）{stats.near} 檔、Minervini 8/8 ＋ C/A/L 交叉 {stats.cross} 檔，撳下方磚即注入同一組條件。磚面數字就係注入條件單獨套用嘅結果；若已有其他條件，結果會再收窄（UNION 注入，唔會取代）。
            </p>
          </InfoButton>
        </>
      }
      right={<span className="text-[12px] font-bold text-[var(--accent)]">策略模版</span>}
    >
      <div className="grid grid-cols-2 gap-2">
        <button
          type="button"
          aria-label={`趨勢模版，Minervini 八項全通過 ${stats.minervini} 檔，套用篩選`}
          onClick={() => onShortcut("minervini")}
          className="rounded-xl bg-[var(--accent)] p-3 text-left text-white"
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[26px] font-bold leading-none tabular-nums">{stats.minervini}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[15px]">↗</span>
          </span>
          <span className="mt-1.5 block text-[12.5px] font-bold opacity-95">趨勢模版</span>
        </button>
        <button
          type="button"
          aria-label={`CAN SLIM 完整通過 ${stats.canSlim} 檔，套用篩選`}
          onClick={() => onShortcut("canSlim")}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[26px] font-bold leading-none tabular-nums">{stats.canSlim}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[13px] text-[var(--accent)]">◆</span>
          </span>
          <span className="mt-1.5 block text-[12.5px] font-bold text-[var(--dim)]">
            CAN SLIM <span className="font-semibold">完整通過</span>
          </span>
        </button>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        <button
          type="button"
          aria-label={`波動收縮 VCP 候選／弱量／確認突破 ${stats.vcpActive} 檔，套用篩選`}
          onClick={() => onShortcut("vcp")}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[20px] font-bold leading-none tabular-nums">{stats.vcpActive}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[12px] text-[var(--accent)]">≋</span>
          </span>
          <span className="mt-1.5 block text-[12px] font-bold text-[var(--dim)]">波動收縮</span>
        </button>
        <button
          type="button"
          aria-label={`杯柄型態候選 ${stats.cupCand} 檔，套用篩選`}
          onClick={() => onShortcut("cup")}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[20px] font-bold leading-none tabular-nums">{stats.cupCand}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[12px] text-[var(--accent)]">∪</span>
          </span>
          <span className="mt-1.5 block text-[12px] font-bold text-[var(--dim)]">杯柄型態</span>
        </button>
        <button
          type="button"
          aria-label={`自選篩選，觀察名單 ${watchCount} 檔，前往觀察名單`}
          onClick={onWatch}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[20px] font-bold leading-none tabular-nums">{watchCount}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[12px] text-[var(--accent)]">★</span>
          </span>
          <span className="mt-1.5 block text-[12px] font-bold text-[var(--dim)]">自選篩選</span>
        </button>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <button
          type="button"
          aria-label={`接近樞紐，距50日樞紐 −3% 至 0% ${stats.near} 檔，套用篩選`}
          onClick={() => onShortcut("nearPivot")}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[20px] font-bold leading-none tabular-nums">{stats.near}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[12px] text-[var(--accent)]">◎</span>
          </span>
          <span className="mt-1.5 block text-[12px] font-bold text-[var(--dim)]">接近樞紐 −3%~0%</span>
        </button>
        <button
          type="button"
          aria-label={`Minervini 8/8 加 CAN SLIM C A L 交叉 ${stats.cross} 檔，套用篩選`}
          onClick={() => onShortcut("cross")}
          className={tile}
        >
          <span className="flex items-start justify-between">
            <span className="font-mono text-[20px] font-bold leading-none tabular-nums">{stats.cross}</span><span className="ml-1 text-[11px] font-bold opacity-80">檔</span>
            <span aria-hidden className="text-[12px] text-[var(--accent)]">✕</span>
          </span>
          <span className="mt-1.5 block text-[12px] font-bold text-[var(--dim)]">Minervini＋C/A/L 交叉</span>
        </button>
      </div>
    </DashCard>
  );
}

function MoversTop3({
  meta,
  rows,
  live,
  onSelect,
  onAll,
}: {
  meta: Meta;
  rows: Stock[];
  live: Live;
  onSelect: (s: Stock) => void;
  onAll: (category: MoverCategory) => void;
}) {
  const [mode, setMode] = useState<"gainer" | "loser" | "volume">("gainer");
  const bySymbol = new Map(rows.map((r) => [r.symbol, r]));
  // Same card, same layout: after a manual refresh the top 3 come from the
  // Yahoo whole-market lists; before that, snapshot values as before.
  const liveMovers: LiveMovers = live?.movers ?? null;
  const items = liveMovers
    ? (mode === "gainer"
        ? liveMovers.gainers
        : mode === "loser"
          ? liveMovers.losers
          : liveMovers.volume
      )
        .slice(0, 3)
        .map((r) => ({
          symbol: r.symbol,
          name: r.name,
          close: r.close,
          dayChangePct: r.dayChangePct,
          volumeRatio50: null as number | null,
          volume: r.volume,
        }))
    : (mode === "gainer"
        ? meta.movers.topGainers
        : mode === "loser"
          ? meta.movers.topLosers
          : meta.movers.volumeSurge
      )
        .slice(0, 3)
        .map((r) => ({
          symbol: r.symbol,
          name: r.name,
          close: r.close,
          dayChangePct: r.dayChangePct,
          volumeRatio50: r.volumeRatio50,
          volume: null as number | null,
        }));
  return (
    <DashCard
      ariaLabel="異動股一覽"
      title={
        <>
          異動股一覽 <span className="text-[12px] font-semibold text-[var(--dim)]">首3位</span>
          <InfoButton title="異動股一覽說明">
            {liveMovers ? (
              <p>即時全市場 Yahoo（day gainers／losers／most actives，可能有延遲）· 各榜刷新時間 {moverTimesSummary(liveMovers)}（部分刷新失敗嘅榜保留舊時間／未刷新標示）：Gainer／Loser 按日漲跌排序，Volume 按成交量排序，唔限於 518 檔掃描池。</p>
            ) : (
              <p>{meta.asOf} 快照（非即時）：Gainer／Loser 按日漲跌排序，Volume 按量比50（對此前 50 日均量）排序。撳頂部刷新掣會改為 Yahoo 即時全市場榜。</p>
            )}
            <p>異動只係描述當日波動，非買入建議。完整 Top 10 排行（升幅／跌幅／成交量／量比異動／跳空／樞紐／RS／行業）在「異動監測」，撳「查看全部」直達對應類別。</p>
          </InfoButton>
        </>
      }
      right={
        <SegToggle
          label="異動股類別"
          value={mode}
          options={[
            ["gainer", "Gainer"],
            ["loser", "Loser"],
            ["volume", "Volume"],
          ]}
          onChange={setMode}
        />
      }
    >
      {items.length === 0 && (
        <p className="py-4 text-center text-[13px] font-semibold text-[var(--dim)]">
          呢個全市場榜尚未成功刷新（無舊值），撳頂部刷新掣再試。
        </p>
      )}
      <ol className="divide-y divide-[var(--surface-container)]">
        {items.map((r, i) => {
          const stock = bySymbol.get(r.symbol);
          const badge =
            mode === "volume"
              ? liveMovers
                ? fmtVolume(r.volume)
                : r.volumeRatio50 !== null
                  ? `${r.volumeRatio50.toFixed(2)}×`
                  : "—"
              : signedPct(r.dayChangePct);
          const badgeCls =
            mode === "volume"
              ? "bg-[var(--surface-container)] text-[var(--dim)]"
              : (r.dayChangePct ?? 0) >= 0
                ? "bg-[var(--green-bg)] text-[var(--green)]"
                : "bg-[var(--red-bg)] text-[var(--red)]";
          return (
            <li key={r.symbol}>
              <button
                type="button"
                aria-label={`查看 ${r.symbol} 詳情，異動第 ${i + 1}，日漲跌 ${signedPct(r.dayChangePct)}`}
                disabled={!stock}
                onClick={() => stock && onSelect(stock)}
                className="flex w-full min-w-0 items-center gap-2 py-2 text-left disabled:opacity-50"
              >
                <span className="w-4 shrink-0 font-mono text-[12px] tabular-nums text-[var(--faint)]">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] font-extrabold leading-tight">{r.symbol}</span>
                  <span className="block truncate text-[12px] text-[var(--dim)]">{r.name}</span>
                </span>
                {stock && <Sparkline data={stock.spark20} width={44} height={20} />}
                <span className="shrink-0 font-mono text-[13.5px] font-bold tabular-nums">{fmt(r.close)}</span>
                <span className={`shrink-0 rounded-full px-2 py-0.5 font-mono text-[12px] font-bold tabular-nums ${badgeCls}`}>
                  {badge}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      <button
        type="button"
        onClick={() =>
          onAll(
            mode === "gainer"
              ? "gainers"
              : mode === "loser"
                ? "losers"
                : liveMovers
                  ? "volume"
                  : "volumeSurge",
          )
        }
        className="mt-1 min-h-9 text-[13px] font-extrabold text-[var(--accent)]"
        aria-label="前往異動監測查看全部 Top 10 排行"
      >
        查看全部排行 →
      </button>
    </DashCard>
  );
}

function RsTop3({
  meta,
  rows,
  onSelect,
  onSector,
  onAll,
}: {
  meta: Meta;
  rows: Stock[];
  onSelect: (s: Stock) => void;
  onSector: (sector: string) => void;
  onAll: (category: MoverCategory) => void;
}) {
  const [mode, setMode] = useState<"market" | "gics">("market");
  const bySymbol = new Map(rows.map((r) => [r.symbol, r]));
  return (
    <DashCard
      ariaLabel="相對強弱"
      title={
        <>
          相對強弱 <span className="text-[12px] font-semibold text-[var(--dim)]">首3位</span>
          <InfoButton title="相對強弱說明">
            <p>Market 為 Muse RS 評級最高三檔（518 檔合併池排名，非官方 IBD 評級）；GICS 為行業中位 Muse RS 最高三個行業，點按套用行業篩選。完整 Top 10 在「異動監測」，撳「查看全部」直達對應類別。</p>
            <p>RS 只描述相對價格強弱，非買入建議。</p>
          </InfoButton>
        </>
      }
      right={
        <SegToggle
          label="相對強弱維度"
          value={mode}
          options={[
            ["market", "Market"],
            ["gics", "GICS"],
          ]}
          onChange={setMode}
        />
      }
    >
      <div className="space-y-2">
        {mode === "market"
          ? meta.rankings.top10ByRs.slice(0, 3).map((r) => {
              const stock = bySymbol.get(r.symbol);
              return (
                <button
                  key={r.symbol}
                  type="button"
                  aria-label={`查看 ${r.symbol} 詳情，RS ${r.rs ?? "—"}`}
                  disabled={!stock}
                  onClick={() => stock && onSelect(stock)}
                  className="flex w-full min-w-0 items-center gap-2 rounded-xl bg-[var(--surface-low)] px-3 py-2.5 text-left disabled:opacity-50"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block text-[15px] font-extrabold leading-tight">{r.symbol}</span>
                    <span className="block truncate text-[12px] text-[var(--dim)]">{r.name}</span>
                  </span>
                  {stock && <Sparkline data={stock.spark20} width={48} height={20} />}
                  <span className="shrink-0 text-right">
                    <span className="block font-mono text-[13.5px] font-bold tabular-nums">{fmt(r.close)}</span>
                    <span
                      className={`block font-mono text-[11.5px] font-bold tabular-nums ${
                        (stock?.dayChangePct ?? 0) >= 0 ? "text-[var(--green)]" : "text-[var(--red)]"
                      }`}
                    >
                      {signedPct(stock?.dayChangePct)}
                    </span>
                  </span>
                  <span className="shrink-0 rounded-full border border-[var(--border)] bg-white px-2 py-0.5 font-mono text-[12px] font-bold tabular-nums text-[var(--accent)]">
                    RS {r.rs ?? "—"}
                  </span>
                </button>
              );
            })
          : meta.rankings.sectorStrength.slice(0, 3).map((r) => (
              <button
                key={r.sector}
                type="button"
                aria-label={`篩選行業 ${SECTOR_ZH[r.sector] ?? r.sector}，中位 RS ${r.medianRs}`}
                onClick={() => onSector(r.sector)}
                className="flex w-full min-w-0 items-center gap-2 rounded-xl bg-[var(--surface-low)] px-3 py-2.5 text-left"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] font-extrabold leading-tight">
                    {SECTOR_ZH[r.sector] ?? r.sector}
                  </span>
                  <span className="block truncate text-[12px] text-[var(--dim)]">
                    {r.sector} · 已排名 {r.count} 檔 · Minervini {r.minerviniPass}
                  </span>
                </span>
                <span className="shrink-0 rounded-full border border-[var(--border)] bg-white px-2 py-0.5 font-mono text-[12px] font-bold tabular-nums text-[var(--accent)]">
                  中位 RS {r.medianRs}
                </span>
              </button>
            ))}
      </div>
      <button
        type="button"
        onClick={() => onAll(mode === "market" ? "rs" : "sectorRs")}
        className="mt-2 min-h-9 text-[13px] font-extrabold text-[var(--accent)]"
        aria-label="前往異動監測查看全部 Top 10 相對強弱排行"
      >
        查看全部排行 →
      </button>
    </DashCard>
  );
}

function SectorHeatmap({
  meta,
  onSector,
}: {
  meta: Meta;
  onSector: (sector: string) => void;
}) {
  const sorted = [...meta.sectorHeatmap].sort(
    (a, b) => b.medianDayChangePct - a.medianDayChangePct,
  );
  const styleFor = (v: number): { background: string; color: string } => {
    if (v >= 0.3) return { background: "#006a63", color: "#ffffff" };
    if (v > 0) return { background: "#99efe5", color: "#004d47" };
    if (v > -0.7) return { background: "#ffe9e5", color: "#93000a" };
    if (v > -1.1) return { background: "#ffdad6", color: "#93000a" };
    return { background: "#ba1a1a", color: "#ffffff" };
  };
  return (
    <DashCard
      ariaLabel="行業熱力圖"
      title={
        <>
          行業熱力圖
          <InfoButton title="行業熱力圖說明">
            <p>
              每格為該 GICS 行業成分股 {meta.asOf} 日漲跌幅的<b>中位數</b>（非行業 ETF 報價），格內檔數為成分數目；點按套用行業篩選。
            </p>
            <p>顏色深淺按中位漲跌幅分級：綠升紅跌。</p>
          </InfoButton>
        </>
      }
      right={<span className="text-[12px] font-semibold text-[var(--dim)]">1D 中位漲跌幅</span>}
    >
      <div className="grid grid-cols-6 gap-1">
        {sorted.map((h, i) => {
          const st = styleFor(h.medianDayChangePct);
          const large = i < 2;
          return (
            <button
              key={h.sector}
              type="button"
              aria-label={`篩選行業 ${SECTOR_ZH[h.sector] ?? h.sector}，中位日漲跌 ${signedPct(h.medianDayChangePct)}，${h.count} 檔`}
              onClick={() => onSector(h.sector)}
              style={st}
              className={`${large ? "col-span-3 min-h-20 p-3" : "col-span-2 min-h-16 p-2"} flex flex-col justify-between rounded-lg text-left`}
            >
              <span className="flex w-full items-start justify-between gap-1">
                <span className={`${large ? "text-[14px]" : "text-[12px]"} font-bold leading-tight`}>
                  {SECTOR_ZH[h.sector] ?? h.sector}
                </span>
                <span className="font-mono text-[10.5px] tabular-nums opacity-80">{h.count}檔</span>
              </span>
              <span
                className={`font-mono ${large ? "text-[19px]" : "text-[15px]"} font-bold tabular-nums`}
              >
                {signedPct(h.medianDayChangePct)}
              </span>
            </button>
          );
        })}
      </div>
    </DashCard>
  );
}
