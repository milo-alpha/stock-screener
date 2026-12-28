// Neon design, adapted to the real snapshot schema (asOf 2026-12-21):
// preset = an array of custom conditions (no preset-only logic). Applying
// a preset UNION-merges its conditions into the custom state: unconfigured
// rules are added, existing/manual rules are retained, and a same-condition
// conflict is last-write-wins with a toast offering per-item revoke and
// revoke-entire-application. Every application is kept in Recent Changes
// so stacking presets or toast expiry never loses a revoke window.
// Attribution (source) is separate from ownership (operationId): revoke
// only touches entries its own operation still owns, and reports the
// actual outcome per item. All ingestion paths normalize first.
// Conditions whose fields the snapshot does not export are greyed out with
// 「本次快照未匯出」 and can never silently produce 0 hits. Horizontal S/R,
// TL trendlines, Multiple Top/Bottom and Channel direction are computed
// server-side from the snapshot chart payloads (muse.structure.v1,
// descriptive and unvalidated) and are selectable conditions.
import { useEffect, useMemo, useRef, useState } from "react";
import type { ApiResponse } from "./api";
import { Modal, useDialog } from "./dialog";
import type { api } from "./api";

export type Stock = ApiResponse<typeof api, "getScan">["results"][number];

export type CondValue = number | [number, number] | string[] | string;
export interface CondEntry {
  value: CondValue;
  /** Attribution: "manual" or the preset / saved-strategy / shortcut id. */
  source: string;
  sourceName?: string;
  /**
   * Ownership: the single application (or manual commit) that last wrote
   * this condition. Revoke only touches entries it still owns, so a later
   * manual edit or a later preset application is never overwritten even
   * if it happens to set the same value.
   */
  operationId?: string;
}
export type CondState = Record<string, CondEntry>;

type Kind = "min" | "max" | "range" | "multi" | "tri" | "stepper";
export interface CondDef {
  id: string;
  cat: string;
  label: string;
  hint?: string;
  kind: Kind;
  options?: [string, string][];
  /** Option values present in the detector set but absent this snapshot. */
  absentOptions?: string[];
  /** Option values that must not be selectable, with the reason why. */
  disabledOptions?: Record<string, string>;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  available: boolean;
  def: CondValue;
  get?: (s: Stock) => number | null;
  test?: (s: Stock, v: CondValue) => boolean;
  fmt: (v: CondValue) => string;
}

const TRI: [string, string][] = [
  ["pass", "通過"],
  ["fail", "不符合"],
  ["unknown", "待補"],
  ["notfail", "非不符合（通過或待補）"],
];
const triTest =
  (get: (s: Stock) => string) =>
  (s: Stock, v: CondValue): boolean =>
    // 非不符合 = pass or unknown only; not_applicable never hits it.
    v === "notfail" ? get(s) === "pass" || get(s) === "unknown" : get(s) === v;
const triFmt = (label: string) => (v: CondValue) =>
  `${label}：${TRI.find(([k]) => k === v)?.[1] ?? String(v)}`;
const multiFmt =
  (label: string, options: [string, string][]) =>
  (v: CondValue): string => {
    const arr = Array.isArray(v) ? (v as string[]) : [];
    const ordered = [...arr].sort(
      (a, b) => options.findIndex(([o]) => o === a) - options.findIndex(([o]) => o === b));
    const names = ordered.map((k) => options.find(([o]) => o === k)?.[1] ?? k);
    return `${label}：${names.join("／")}`;
  };
const inMulti = (v: CondValue, key: string) =>
  Array.isArray(v) && (v as string[]).includes(key);

const MINERVINI: [string, string][] = [
  ["price_above_150_200", "規則1 現價 > 150/200日線"],
  ["ma150_above_200", "規則2 150日線 > 200日線"],
  ["ma200_rising", "規則3 200日線呈升勢"],
  ["ma50_above_150_200", "規則4 50日線 > 150/200日線"],
  ["price_above_50", "規則5 現價 > 50日線"],
  ["above_52w_low", "規則6 高於52週低 ≥30%"],
  ["near_52w_high", "規則7 距52週高 ≤25%"],
  ["relative_strength", "規則8 RS ≥ 70"],
];
const CANSLIM: [string, string][] = [
  ["C", "C 最新季 EPS 增長"],
  ["A", "A 年度 EPS 增長"],
  ["N", "N 新高／催化"],
  ["S", "S 供需（突破量能）"],
  ["L", "L 領先者 RS"],
  ["I", "I 機構支持"],
  ["M", "M 市場方向"],
];
// Single sector-label map for the whole panel (App imports this).
export const SECTOR_ZH: Record<string, string> = {
  "Information Technology": "資訊科技",
  "Health Care": "醫療保健",
  Financials: "金融",
  "Consumer Discretionary": "非必需消費",
  "Communication Services": "通訊服務",
  Industrials: "工業",
  "Consumer Staples": "必需消費",
  Energy: "能源",
  Utilities: "公用事業",
  "Real Estate": "房地產",
  Materials: "原材料",
};
const SECTORS = Object.keys(SECTOR_ZH);
const CHART_TYPES: [string, string][] = [
  ["DOUBLE_BOTTOM", "雙底"], ["DOUBLE_TOP", "雙頂"],
  ["HEAD_SHOULDERS", "頭肩頂"], ["INVERSE_HEAD_SHOULDERS", "頭肩底"],
  ["ASCENDING_TRIANGLE", "上升三角形"], ["DESCENDING_TRIANGLE", "下降三角形"],
  ["SYMMETRIC_TRIANGLE", "對稱三角形"], ["BULL_FLAG", "牛旗"],
  ["BEAR_FLAG", "熊旗"], ["HIGH_TIGHT_FLAG", "高而緊旗形"],
  ["RISING_WEDGE", "上升楔形"], ["FALLING_WEDGE", "下降楔形"],
  ["BROADENING_TOP", "擴散頂"], ["BROADENING_BOTTOM", "擴散底"],
  ["PIPE_TOP", "管狀頂"], ["PIPE_BOTTOM", "管狀底"],
  ["ISLAND_REVERSAL_TOP", "島形反轉頂"], ["ISLAND_REVERSAL_BOTTOM", "島形反轉底"],
  ["CHANNEL", "通道"], ["RECTANGLE", "矩形區間"],
  ["CUP_HANDLE_CHART", "杯柄（圖表）"],
];
const CANDLE_TYPES: [string, string][] = [
  ["hammer", "錘頭"], ["inverted_hammer", "倒錘頭"], ["hanging_man", "吊人"],
  ["shooting_star", "流星"], ["bullish_engulfing", "看漲吞沒"],
  ["bearish_engulfing", "看跌吞沒"], ["piercing", "刺透形態"],
  ["dark_cloud", "烏雲蓋頂"], ["morning_star", "早晨之星"],
  ["evening_star", "黃昏之星"], ["bullish_harami", "看漲孕線"],
  ["bearish_harami", "看跌孕線"], ["doji", "十字星"],
  ["bullish_marubozu", "大陽燭"], ["bearish_marubozu", "大陰燭"],
  ["three_white_soldiers", "三白兵"], ["three_black_crows", "三黑鴉"],
];

// Unified Pattern Scan catalog (65 detectors, muse.pattern_engine.v1).
// Zero-hit types are absent options (runtime-derived from rows; the
// static list is only the no-rows fallback for saved-strategy load).
const PS_TYPES: [string, string][] = [
  ["SYMMETRIC_TRIANGLE_BULLISH", "對稱三角形（上升背景）"],
  ["SYMMETRIC_TRIANGLE_BEARISH", "對稱三角形（下降背景）"],
  ["DOUBLE_BOTTOM", "雙底"],
  ["DOUBLE_TOP", "雙頂"],
  ["BULL_FLAG", "牛旗"],
  ["BEAR_FLAG", "熊旗"],
  ["FALLING_WEDGE", "下降楔形"],
  ["RISING_WEDGE", "上升楔形"],
  ["TRIPLE_BOTTOM", "三重底"],
  ["TRIPLE_TOP", "三重頂"],
  ["INVERSE_HEAD_SHOULDERS", "頭肩底"],
  ["HEAD_SHOULDERS", "頭肩頂"],
  ["CUP_HANDLE", "杯柄"],
  ["INVERSE_CUP_HANDLE", "倒杯柄（熊市杯）"],
  ["ROUNDING_BOTTOM", "圓底"],
  ["ROUNDING_TOP", "圓頂"],
  ["ASCENDING_TRIANGLE", "上升三角形"],
  ["DESCENDING_TRIANGLE", "下降三角形"],
  ["SYMMETRIC_TRIANGLE", "對稱三角形"],
  ["HIGH_TIGHT_FLAG", "高而緊旗形"],
  ["VCP", "VCP"],
  ["RECTANGLE", "矩形區間"],
  ["CHANNEL_UP", "上升通道"],
  ["CHANNEL_DOWN", "下降通道"],
  ["CHANNEL", "通道"],
  ["BROADENING_BOTTOM", "擴散底"],
  ["BROADENING_TOP", "擴散頂"],
  ["MULTIPLE_BOTTOM", "多重底"],
  ["MULTIPLE_TOP", "多重頂"],
  ["PIPE_BOTTOM", "管狀底"],
  ["PIPE_TOP", "管狀頂"],
  ["ISLAND_REVERSAL_BOTTOM", "島形反轉底"],
  ["ISLAND_REVERSAL_TOP", "島形反轉頂"],
  ["HORIZONTAL_SUPPORT", "水平支撐"],
  ["HORIZONTAL_RESISTANCE", "水平阻力"],
  ["TL_SUPPORT", "趨勢線支撐"],
  ["TL_RESISTANCE", "趨勢線阻力"],
  ["ABCD_BULLISH", "ABCD（看漲）"],
  ["BROADENING_WEDGE_ASCENDING", "擴散楔形上升"],
  ["WOLFE_WAVE_BULLISH", "Wolfe Wave（看漲）"],
  ["DIAMOND_BOTTOM", "菱形底"],
  ["HORN_TOP", "角狀頂"],
  ["DIAMOND_TOP", "菱形頂"],
  ["BAT_BULLISH", "Bat（看漲）"],
  ["ASCENDING_SCALLOP", "上升扇貝"],
  ["CRAB_BULLISH", "Crab（看漲）"],
  ["BEAR_PENNANT", "熊三角旗"],
  ["DESCENDING_SCALLOP", "下降扇貝"],
  ["WOLFE_WAVE_BEARISH", "Wolfe Wave（看跌）"],
  ["BROADENING_RIGHT_ANGLED_DESCENDING", "擴散直角下降"],
  ["ABCD_BEARISH", "ABCD（看跌）"],
  ["BROADENING_WEDGE_DESCENDING", "擴散楔形下降"],
  ["HORN_BOTTOM", "角狀底"],
  ["BULL_PENNANT", "牛三角旗"],
  ["BUTTERFLY_BEARISH", "Butterfly（看跌）"],
  ["BROADENING_RIGHT_ANGLED_ASCENDING", "擴散直角上升"],
  ["GARTLEY_BEARISH", "Gartley（看跌）"],
  ["BARR_BOTTOM", "Bump-and-Run 底"],
  ["GARTLEY_BULLISH", "Gartley（看漲）"],
  ["BAT_BEARISH", "Bat（看跌）"],
  ["BARR_TOP", "Bump-and-Run 頂"],
  ["BUTTERFLY_BULLISH", "Butterfly（看漲）"],
  ["CRAB_BEARISH", "Crab（看跌）"],
  ["COMPLEX_HEAD_SHOULDERS", "複雜頭肩頂"],
  ["COMPLEX_INVERSE_HEAD_SHOULDERS", "複雜頭肩底"],
];
export const PS_STATUS_ZH: Record<string, string> = {
  forming: "形成中", just_breakout: "剛突破", confirmed: "已確認",
  extended: "已延伸", expired: "已過期／失效",
};
export const PS_TIMEFRAME_ZH: Record<string, string> = {
  daily: "日線", weekly: "週線", monthly: "月線",
};
const psNameZh = (pattern: string) =>
  PS_TYPES.find(([k]) => k === pattern)?.[1] ?? pattern;
const psEntries = (s: Stock) => s.patternScan.entries ?? [];

const chartPats = (s: Stock) =>
  s.chartPat.primary ? [s.chartPat.primary, ...s.chartPat.secondary] : s.chartPat.secondary;
const pivotDistPct = (s: Stock): number | null => {
  const p = s.canSlim.evidence.S?.pivot ?? null;
  // Round off float noise so an exact -3.00% (97 vs pivot 100) is not
  // excluded from a [-3, 0] range by 3e-15.
  return p && p > 0 ? Math.round((s.close / p - 1) * 100 * 1e6) / 1e6 : null;
};
const epsCGrowth = (s: Stock): number | null => {
  const c = s.canSlim.evidence.C;
  if (!c || c.prior.val <= 0) return null;
  return (c.current.val / c.prior.val - 1) * 100;
};

function num(
  id: string, cat: string, label: string, kind: "min" | "max" | "range" | "stepper",
  min: number, max: number, step: number, unit: string, def: CondValue,
  get: (s: Stock) => number | null, hint?: string,
): CondDef {
  return {
    id, cat, label, kind, min, max, step, unit, def, get, hint, available: true,
    fmt: (v) =>
      Array.isArray(v)
        ? `${label} ${(v as [number, number])[0]}${unit} 至 ${(v as [number, number])[1]}${unit}`
        : `${label} ${kind === "max" ? "≤" : "≥"} ${v}${unit}`,
  };
}
function multi(
  id: string, cat: string, label: string, options: [string, string][],
  def: string[], test: (s: Stock, v: CondValue) => boolean,
  hint?: string, absentOptions?: string[],
): CondDef {
  return {
    id, cat, label, kind: "multi", options, def, test, hint, absentOptions,
    available: true, fmt: multiFmt(label, options),
  };
}
function unavailable(id: string, cat: string, label: string, hint: string): CondDef {
  return {
    id, cat, label, kind: "min", min: 0, max: 100, step: 1, unit: "%",
    def: 0, available: false, hint, fmt: () => label,
  };
}

export const COND_DEFS: CondDef[] = [
  // 趨勢與強度
  num("rs_rating", "趨勢與強度", "Muse RS 評級", "min", 1, 99, 1, "", 80,
    (s) => s.rs?.rating ?? null, "合併池內排名，非 IBD 官方評級"),
  num("rs_pct", "趨勢與強度", "RS 百分位", "min", 0, 100, 1, "", 80,
    (s) => s.rs?.percentile ?? null),
  multi("rs_ranked", "趨勢與強度", "RS 排名狀態",
    [["ranked", "已排名"], ["unranked", "未排名（歷史不足）"]], ["ranked"],
    (s, v) => inMulti(v, s.rs ? "ranked" : "unranked")),
  num("change20", "趨勢與強度", "20日升幅", "range", -30, 60, 1, "%", [0, 60],
    (s) => {
      const a = s.spark20[0]; const b = s.spark20[s.spark20.length - 1];
      return a && b && a > 0 ? (b / a - 1) * 100 : null;
    }),
  num("close_price", "趨勢與強度", "收市價", "range", 0, 1000, 5, "", [10, 1000],
    (s) => s.close),
  multi("vs_sma50", "趨勢與強度", "現價 vs SMA50",
    [["up", "SMA50 之上"], ["down", "SMA50 之下"]], ["up"],
    (s, v) => s.candle.macroTrend !== null && inMulti(v, s.candle.macroTrend),
    "以蠟燭模組宏觀趨勢標籤判定"),
  // Minervini
  num("min_passed", "Minervini", "Minervini 通過數", "stepper", 0, 8, 1, "/8", 8,
    (s) => s.minervini.passed),
  {
    id: "min_status", cat: "Minervini", label: "Minervini 整體", kind: "tri",
    options: TRI, def: "pass", available: true,
    test: triTest((s) => s.minervini.status), fmt: triFmt("Minervini 整體"),
  },
  ...MINERVINI.map(([key, label]): CondDef => ({
    id: `min_${key}`, cat: "Minervini", label, kind: "tri", options: TRI,
    def: "pass", available: true,
    test: triTest((s) => s.minervini.rules[key] ?? "unknown"),
    fmt: triFmt(label),
  })),
  // CAN SLIM
  multi("can_group", "CAN SLIM", "CAN SLIM 分組",
    [["完整通過", "完整通過"], ["待補證據", "待補證據"], ["不符合", "不符合"]],
    ["完整通過"], (s, v) => inMulti(v, s.canSlim.group),
    "完整通過要七項全 pass（含已 enforced 嘅 I）；本次快照 M 全池未通過，完整通過 0 檔屬證據狀態"),
  ...CANSLIM.map(([key, label]): CondDef => ({
    id: `can_${key}`, cat: "CAN SLIM", label, kind: "tri", options: TRI,
    def: "pass", available: true,
    test: triTest((s) => s.canSlim.rules[key] ?? "unknown"),
    fmt: triFmt(label),
    hint: key === "I" ? "I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）；ledger／現池計數見總覽機構持股報告，未知永不迫做 pass/fail" :
      key === "N" ? "創 252 日新高可判通過；8-K 只作申報證據，未創高者待補" :
      key === "M" ? "本地市場代理，非 IBD 確認" : undefined,
  })),
  num("eps_c_growth", "CAN SLIM", "EPS C 同比增長", "min", -100, 300, 5, "%", 25,
    epsCGrowth, "去年同期 EPS ≤ 0 時不可比，該檔不命中"),
  num("eps_a_cagr", "CAN SLIM", "EPS A 三年 CAGR", "min", -50, 100, 5, "%", 25,
    (s) => {
      const c = s.canSlim.evidence.A?.cagr;
      return c === null || c === undefined ? null : c * 100;
    }),
  num("eps_a_years", "CAN SLIM", "EPS A 年度數據年數", "stepper", 0, 4, 1, "年", 4,
    (s) => s.canSlim.evidence.A?.annualEps?.length ?? 0),
  multi("eps_a_rising", "CAN SLIM", "EPS A 逐年上升",
    [["yes", "逐年上升"], ["no", "非逐年上升"]], ["yes"],
    (s, v) => {
      const a = s.canSlim.evidence.A?.annualEps;
      if (!a || a.length < 2) return false;
      const rising = a.every((x, i) => i === 0 || x > (a[i - 1] ?? Infinity));
      return inMulti(v, rising ? "yes" : "no");
    }),
  multi("catalyst_8k", "CAN SLIM", "近30日 8-K 申報",
    [["recent", "有申報"], ["none", "無申報"]], ["recent"],
    (s, v) => inMulti(v, s.catalystProxy.recent8k ? "recent" : "none"),
    "已核實申報事件證據，非催化證明"),
  // SEC 13F primary evidence (2026Q2->Q3 comparable-panel manager
  // count delta, 517/518; VYLR unknown / XOM quarantined => null,
  // never hits). Raw delta only; official I is the can_I condition.
  num("sec13f_delta", "CAN SLIM", "13F QoQ manager 增減", "min", -500, 1000, 10, "", 0,
    (s) => s.sec13f.panelDelta,
    "SEC 13F primary 證據（comparable panel）；unknown／quarantined 不命中；原始增減唔等於正式 I 結果（門檻見 can_I）"),
  num("sec13f_managers", "CAN SLIM", "13F panel manager 數", "min", 0, 7000, 100, "", 1000,
    (s) => s.sec13f.panelManagersCurr,
    "今季 comparable panel 內持有 manager 數（描述 only）"),
  multi("pinned_broadening", "CAN SLIM", "Pinned 13F 贊助廣度（release）",
    [["pass", "擴闊中（增減 > 0）"], ["fail", "未擴闊（增減 ≤ 0）"]], ["pass"],
    (s, v) => inMulti(v, s.pinned.broadening.outcome),
    "Engine release pinned feature（含 amendments／遲報 panel）；unknown（XOM artifact／VYLR 無對照）不命中；描述 only，正式 I 見 can_I"),
  // I v1 ENFORCED (i.public_13f_broadening.v1): H1>=20 and
  // gain>=max(5,ceil(5% H0)) on the comparable cohort (resolution
  // 98.13% >= 95%). Ledger / current-pool counts live in the scan
  // payload meta (institutional.iShadow, computed server-side from the
  // embedded rows) — not repeated here. This outcome IS official I;
  // this condition is kept for provenance (H0/H1 detail in why-matched)
  // and always agrees with can_I. Enforced 2026-12-22 by operator
  // decision; promotion gate UNMET (1/2, 0/2), not a gate pass.
  multi("i_shadow", "CAN SLIM", "I v1（13F 廣度，enforced）",
    [["pass", "通過"], ["fail", "未通過"],
     ["unknown", "未知"], ["not_applicable", "不適用"]], ["pass"],
    (s, v) => inMulti(v, s.sec13f.iShadow.outcome),
    "i.public_13f_broadening.v1 enforced：H1≥20 且增減≥max(5, ceil(5% H0))，cohort 解析 98.13%≥95%；ledger／現池計數見總覽機構持股報告。結果就係正式 I（同上方「I 機構支持」一致，呢個條件保留 provenance）。I 已 enforced（2026-12-22 operator 決定；promotion gate 未過：quarter pairs 1/2、scheduled candidates 0/2，非 gate pass）"),
  // 圖表形態 (primary + secondary, any match)
  multi("chart_type", "圖表形態", "圖表形態類型", CHART_TYPES, ["BULL_FLAG"],
    (s, v) => chartPats(s).some((p) => inMulti(v, p.pattern)),
    "主／次形態任一命中；21 種逐種可選",
    ["HIGH_TIGHT_FLAG", "ISLAND_REVERSAL_TOP", "ISLAND_REVERSAL_BOTTOM", "CUP_HANDLE_CHART"]),
  multi("chart_status", "圖表形態", "圖表形態狀態",
    [["candidate", "候選"], ["confirmed", "已確認（未延伸）"], ["extended", "已延伸（確認後 >5%）"],
     ["invalidated", "已失效"], ["similar_not_uptrend", "結構相似・未處上升趨勢"]],
    ["candidate"],
    (s, v) => chartPats(s).some((p) =>
      inMulti(v, p.extended && p.status === "confirmed" ? "extended" : p.status))),
  multi("chart_dir", "圖表形態", "圖表形態方向",
    [["bullish", "看漲"], ["bearish", "看跌"], ["neutral", "中性"]], ["bullish"],
    (s, v) => chartPats(s).some((p) => inMulti(v, p.direction))),
  num("chart_dist", "圖表形態", "主形態距觸發價", "range", -30, 30, 1, "%", [-3, 0],
    (s) => s.chartPat.primary?.distPct ?? null),
  num("chart_target_dist", "圖表形態", "主形態量度目標距離", "range", -50, 100, 5, "%", [5, 100],
    (s) => {
      const t = s.chartPat.primary?.target;
      return t && s.close > 0 ? (t / s.close - 1) * 100 : null;
    }, "目標不合理（非正／錯邊／>100%）已設為 —，該檔不命中"),
  multi("multiple_pattern", "圖表形態", "Multiple Top/Bottom 多重頂／底",
    [["multiple_top", "Multiple Top 多重頂"], ["multiple_bottom", "Multiple Bottom 多重底"]],
    ["multiple_bottom"],
    (s, v) =>
      (inMulti(v, "multiple_top") && s.structure.multipleTop !== null) ||
      (inMulti(v, "multiple_bottom") && s.structure.multipleBottom !== null),
    "自行計算 · 描述性 · 未驗證（pilot）：≥3 個已確認 swing（±3日）喺 1% 帶寬內、相隔≥8日、最近觸碰≤40日、水平距現價 −3%~+8%（底鏡像）、中間回撤≥3%"),
  multi("channel_dir", "圖表形態", "Channel 通道方向",
    [["up", "Channel Up 上升通道"], ["down", "Channel Down 下降通道"], ["flat", "橫行通道"]],
    ["up"],
    (s, v) => s.structure.channel !== null && inMulti(v, s.structure.channel.direction),
    "自行計算 · 描述性 · 未驗證；只適用已有通道形態嘅股票，方向由近60日收市回歸斜率判定（±1%/20日內為橫行）"),
  // 統一形態 (Phase 6, Pattern Scan data): quality/RR/timeframe/
  // status/direction/type/dist are GROUPED same-instance conditions —
  // one pattern instance must satisfy all of them together (see
  // COND_GROUPS). quality = geometric fit, not probability; RR =
  // descriptive level arithmetic, not advice; RR unknown (null +
  // reason) is 待補, never zero and never a silent fail.
  multi("ps_type", "統一形態", "統一形態類型（Pattern Scan）", PS_TYPES,
    ["DOUBLE_BOTTOM"],
    (s, v) => psEntries(s).some((e) => inMulti(v, e.pattern)),
    "65 種偵測器逐種可選；與下方狀態／方向／週期／質素／RR 同一實例判定",
    ["CUP_HANDLE", "ISLAND_REVERSAL_TOP", "ISLAND_REVERSAL_BOTTOM",
     "COMPLEX_HEAD_SHOULDERS", "COMPLEX_INVERSE_HEAD_SHOULDERS"]),
  multi("ps_status", "統一形態", "統一形態狀態",
    [["forming", "形成中"], ["just_breakout", "剛突破"],
     ["confirmed", "已確認"], ["extended", "已延伸"],
     ["expired", "已過期／失效"]],
    ["forming", "just_breakout", "confirmed"],
    (s, v) => psEntries(s).some((e) => inMulti(v, e.status5))),
  multi("ps_direction", "統一形態", "統一形態方向",
    [["bullish", "看漲"], ["bearish", "看跌"], ["neutral", "中性"]],
    ["bullish"],
    (s, v) => psEntries(s).some((e) => inMulti(v, e.direction))),
  multi("ps_timeframe", "統一形態", "統一形態週期",
    [["daily", "日線"], ["weekly", "週線"], ["monthly", "月線"]],
    ["daily"],
    (s, v) => psEntries(s).some((e) => inMulti(v, e.timeframe)),
    "1H/4H 無數據源，未匯出，唔會捏造"),
  num("ps_quality", "統一形態", "統一形態質素（幾何契合）", "min",
    0, 100, 5, "", 70,
    (s) => (psEntries(s).length
      ? Math.max(...psEntries(s).map((e) => e.quality)) : null),
    "0–100 幾何契合度，唔係勝率"),
  num("ps_rr", "統一形態", "統一形態 RR", "min", 0, 5, 0.1, "", 1,
    (s) => {
      const known = psEntries(s).filter((e) => e.rr !== null);
      return known.length ? Math.max(...known.map((e) => e.rr as number)) : null;
    },
    "描述性水平運算（入場／止蝕／量度目標），非建議；RR 未知屬待補"),
  {
    id: "ps_dist", cat: "統一形態", label: "統一形態距觸發價",
    kind: "range", min: -30, max: 30, step: 1, unit: "%",
    def: [-5, 0], available: true,
    test: (s, v) => {
      const [lo, hi] = v as [number, number];
      return psEntries(s).some(
        (e) => e.distPct !== null && e.distPct >= lo && e.distPct <= hi);
    },
    fmt: (v) => Array.isArray(v)
      ? `統一形態距觸發價 ${(v as [number, number])[0]}% 至 ${(v as [number, number])[1]}%`
      : `統一形態距觸發價 ${v}%`,
  },
  // VCP・杯柄・樞紐
  multi("pat_type", "VCP・杯柄", "VCP／杯柄類型",
    [["VCP", "VCP 波動收縮"], ["CUP", "杯柄"]], ["VCP"],
    (s, v) => {
      const p = s.pat.pattern ?? "";
      return (inMulti(v, "VCP") && p === "VCP") || (inMulti(v, "CUP") && p.includes("CUP"));
    }, "杯柄本次快照可以係 0 檔，照實顯示 0，唔會靜默取消條件"),
  multi("pat_state", "VCP・杯柄", "VCP／杯柄狀態",
    [["candidate", "候選"], ["weak_breakout", "弱量突破"], ["confirmed_breakout", "確認突破"],
     ["extended", "已延伸"], ["similar_not_uptrend", "結構相似・未處上升趨勢"],
     ["invalidated", "已失效"], ["expired", "已過期"], ["no_setup", "無形態"],
     ["insufficient_data", "數據不足"]],
    ["candidate"],
    (s, v) => inMulti(v, s.pat.state === "weak" ? "weak_breakout"
      : s.pat.state === "confirmed" ? "confirmed_breakout" : s.pat.state)),
  num("pat_dist", "VCP・杯柄", "距形態樞紐", "range", -20, 10, 1, "%", [-3, 0],
    (s) => s.pat.distPct),
  num("vcp_count", "VCP・杯柄", "VCP 收縮次數", "stepper", 0, 5, 1, "次", 2,
    (s) => (s.pat.pattern === "VCP" ? s.pat.contractions.length : null)),
  num("vcp_first_depth", "VCP・杯柄", "VCP 首次收縮深度", "max", 3, 40, 1, "%", 25,
    (s) => (s.pat.pattern === "VCP" && s.pat.contractions[0] !== undefined
      ? s.pat.contractions[0] * 100 : null)),
  num("vcp_last_depth", "VCP・杯柄", "VCP 末次收縮深度", "max", 1, 20, 1, "%", 10,
    (s) => {
      if (s.pat.pattern !== "VCP") return null;
      const c = s.pat.contractions[s.pat.contractions.length - 1];
      return c !== undefined ? c * 100 : null;
    }),
  multi("pat_trend_ok", "VCP・杯柄", "形態趨勢前置條件",
    [["yes", "處上升趨勢"], ["no", "未處上升趨勢"]], ["yes"],
    (s, v) => s.pat.trendOk !== null && inMulti(v, s.pat.trendOk ? "yes" : "no")),
  num("atr_pct", "VCP・杯柄", "ATR14 佔價", "range", 0, 13, 0.5, "%", [0, 4],
    (s) => (s.pat.atr14 && s.close > 0 ? (s.pat.atr14 / s.close) * 100 : null)),
  unavailable("cup_depth", "VCP・杯柄", "杯深", "杯柄幾何未匯出至快照"),
  unavailable("handle_depth", "VCP・杯柄", "柄深", "杯柄幾何未匯出至快照"),
  unavailable("cup_duration", "VCP・杯柄", "杯柄時長", "杯柄幾何未匯出至快照"),
  // Structure (muse.structure.v1): self-computed from the snapshot chart
  // payloads, descriptive and unvalidated — not Finviz labels.
  multi("sr_zone", "VCP・杯柄", "Horizontal S/R 水平支撐／阻力",
    [["near_support", "近支撐（≤3%）"], ["near_resistance", "近阻力（≤3%）"],
     ["at_price", "現價在區內"], ["many_touches", "有觸碰≥4次區"]],
    ["near_support"],
    (s, v) => {
      const sr = s.structure.sr;
      return (inMulti(v, "near_support") && sr.support !== null && Math.abs(sr.support.distPct) <= 3) ||
        (inMulti(v, "near_resistance") && sr.resistance !== null && Math.abs(sr.resistance.distPct) <= 3) ||
        (inMulti(v, "at_price") && sr.atPrice !== null) ||
        (inMulti(v, "many_touches") && sr.maxTouches >= 4);
    },
    "自行計算 · 描述性 · 未驗證；最近支撐／阻力區中點距現價，觸碰次數作證據"),
  num("sr_support_dist", "VCP・杯柄", "距最近支撐區", "range", -30, 0, 1, "%", [-3, 0],
    (s) => s.structure.sr.support?.distPct ?? null,
    "自行計算 · 描述性 · 未驗證；無支撐區（現價下方無區）屬不適用"),
  num("sr_resistance_dist", "VCP・杯柄", "距最近阻力區", "range", 0, 30, 1, "%", [0, 3],
    (s) => s.structure.sr.resistance?.distPct ?? null,
    "自行計算 · 描述性 · 未驗證；無阻力區（現價上方無區）屬不適用"),
  num("sr_touches", "VCP・杯柄", "S/R 區最多觸碰次數", "stepper", 2, 8, 1, "次", 4,
    (s) => s.structure.sr.maxTouches,
    "自行計算 · 描述性 · 未驗證；觸碰次數係證據，唔係強弱評分"),
  multi("trendline", "VCP・杯柄", "趨勢線 TL Resistance／Support",
    [["tl_resistance", "TL Resistance 阻力線"], ["tl_support", "TL Support 支撐線"],
     ["tl_near", "近趨勢線（投影≤3%）"], ["tl_up", "上升趨勢線"], ["tl_down", "下降趨勢線"]],
    ["tl_support"],
    // Same-instance: one trendline must satisfy every selected
    // category (kind / near / direction); OR only within a category.
    (s, v) => s.structure.trendlines.some((t) => {
      const kinds = ["tl_resistance", "tl_support"].filter((k) => inMulti(v, k));
      const dirs = ["tl_up", "tl_down"].filter((k) => inMulti(v, k));
      return (kinds.length === 0 ||
          kinds.some((k) => t.kind === (k === "tl_resistance" ? "resistance" : "support"))) &&
        (!inMulti(v, "tl_near") || Math.abs(t.distPct) <= 3) &&
        (dirs.length === 0 ||
          dirs.some((k) => t.direction === (k === "tl_up" ? "up" : "down")));
    }),
    "自行計算 · 描述性 · 未驗證；已確認轉折趨勢線外推至最後一棒，斜率 ±0.5%/20日內為橫行"),
  // S 代理與樞紐
  multi("s_mode", "S 代理與樞紐", "S 代理模式（任一通過）",
    [["base_high", "50日收市新高代理"], ["pattern", "形態樞紐"], ["recent_breakout", "確認突破5日內"]],
    ["base_high"],
    (s, v) => (["base_high", "pattern", "recent_breakout"] as const).some(
      (k) => inMulti(v, k) && s.sModes[k].status === "pass"),
    "三模式可多選，任一模式通過即命中"),
  num("breakout_vol", "S 代理與樞紐", "突破量比", "min", 0, 3, 0.1, "×", 1.4,
    (s) => s.pat.confirmVolRatio ?? s.sModes.recent_breakout.confirmVolRatio),
  num("pivot_dist50", "S 代理與樞紐", "距50日樞紐", "range", -20, 20, 1, "%", [-3, 0],
    pivotDistPct),
  // 燭台 (each condition: any signal in last 3 days)
  multi("candle_type", "燭台", "燭台形態類型", CANDLE_TYPES, ["hammer"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.key)),
    "17 種逐種可選，近3日任一訊號命中"),
  multi("candle_bias", "燭台", "燭台 bias",
    [["bullish", "看漲"], ["bearish", "看跌"], ["neutral", "中性"]], ["bullish"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.bias))),
  multi("candle_dir", "燭台", "燭台方向",
    [["bullish", "看漲"], ["bearish", "看跌"], ["neutral", "中性"]], ["bullish"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.direction))),
  multi("candle_short_trend", "燭台", "短線趨勢（5日）",
    [["up", "上升"], ["down", "下降"], ["sideways", "橫行"]], ["up"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.shortTrend))),
  multi("candle_macro_trend", "燭台", "宏觀趨勢（vs SMA50）",
    [["up", "上升"], ["down", "下降"]], ["up"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.macroTrend))),
  num("candle_strength", "燭台", "燭台強度", "stepper", 1, 3, 1, "星", 2,
    (s) => (s.candle.signals.length
      ? Math.max(...s.candle.signals.map((g) => g.strength)) : null)),
  multi("candle_confirm", "燭台", "燭台待確認",
    [["yes", "待確認"], ["no", "無需確認"]], ["no"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.needsConfirm ? "yes" : "no"))),
  multi("candle_vol_confirm", "燭台", "燭台量能確認",
    [["yes", "有量能確認"], ["no", "無量能確認"]], ["yes"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.volumeConfirm ? "yes" : "no"))),
  multi("candle_near_key", "燭台", "燭台近關鍵位",
    [["yes", "近關鍵位"], ["no", "非近關鍵位"]], ["yes"],
    (s, v) => s.candle.signals.some((g) => inMulti(v, g.nearKeyLevel ? "yes" : "no"))),
  num("candle_bars_ago", "燭台", "燭台訊號距今", "max", 0, 2, 1, "日", 0,
    (s) => (s.candle.signals.length
      ? Math.min(...s.candle.signals.map((g) => g.barsAgo)) : null)),
  // 量能異動
  num("vol_ratio", "量能異動", "量比50", "min", 0, 4, 0.1, "×", 1.4,
    (s) => s.volumeRatio50, "成交量 ÷ 此前50日均量"),
  num("dollar_vol", "量能異動", "成交額", "min", 0, 1000, 10, "M", 100,
    (s) => (s.dollarVolume !== null ? s.dollarVolume / 1e6 : null)),
  num("day_change", "量能異動", "日漲跌", "range", -10, 25, 0.5, "%", [0, 25],
    (s) => s.dayChangePct),
  num("gap_pct", "量能異動", "跳空", "range", -10, 25, 0.5, "%", [0, 25],
    (s) => s.gapPct),
  num("range_pct", "量能異動", "日波幅", "min", 0, 12, 0.5, "%", 3,
    (s) => s.rangePct),
  // 分類
  multi("sector", "分類", "行業（GICS）",
    SECTORS.map((x) => [x, SECTOR_ZH[x] ?? x] as [string, string]),
    ["Information Technology"], (s, v) => inMulti(v, s.sector)),
  multi("index_member", "分類", "指數成分",
    [["SPX", "SPX 標普500"], ["NDX", "NDX 納指100"], ["DJI", "DJI 道指30"]],
    ["SPX"], (s, v) => s.indices.some((i) => inMulti(v, i)),
    "成分可重疊，任一命中"),
];

export const COND_BY_ID = new Map(COND_DEFS.map((d) => [d.id, d]));
export const COND_CATS = [...new Set(COND_DEFS.map((d) => d.cat))];

// ---- Normalization: every ingestion path (preset apply, overview/sector
// shortcut, manual commit, saved-strategy load, JSON import) funnels
// through here. Unknown ids, unavailable （未匯出） conditions, absent
// （未出現） or disabled option values are dropped with a stated reason,
// never silently executed; numbers are clamped to the def range and
// multi values deduped into option order, so equal condition sets always
// serialize identically.
export interface DroppedCond {
  condId: string;
  reason: string;
}
let opCounter = 0;
export function newOperationId(prefix = "op"): string {
  opCounter += 1;
  return `${prefix}-${Date.now().toString(36)}-${opCounter}`;
}
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));
function roundToStep(n: number, step: number): number {
  const r = Math.round(n / step) * step;
  return Math.round(r * 1000) / 1000;
}
/** Runtime absent options per condition, derived from the actual
    rows (see runtimeAbsentOptions). When supplied it overrides the
    static absentOptions fallback, so a reseed that introduces a
    previously-absent type (e.g. HIGH_TIGHT_FLAG / cup chart) makes
    it selectable automatically, and a type that disappears becomes
    未出現 instead of a phantom selectable 0-hit option. */
export type AbsentMap = Record<string, string[]>;

export function runtimeAbsentOptions(rows: Stock[]): AbsentMap {
  const present = (pick: (s: Stock) => string[]) => {
    const set = new Set<string>();
    for (const s of rows) for (const k of pick(s)) set.add(k);
    return set;
  };
  const absentFor = (id: string, seen: Set<string>) =>
    (COND_BY_ID.get(id)?.options ?? [])
      .map(([k]) => k)
      .filter((k) => !seen.has(k));
  return {
    chart_type: absentFor("chart_type",
      present((s) => chartPats(s).map((x) => x.pattern))),
    candle_type: absentFor("candle_type",
      present((s) => s.candle.signals.map((g) => g.key))),
    ps_type: absentFor("ps_type",
      present((s) => psEntries(s).map((e) => e.pattern))),
  };
}
export const effectiveAbsent = (
  def: CondDef, absent?: AbsentMap,
): string[] | undefined => absent?.[def.id] ?? def.absentOptions;

export function normalizeValue(
  def: CondDef, raw: unknown, absent?: AbsentMap,
): { value: CondValue | null; reason?: string } {
  if (!def.available) return { value: null, reason: "本次快照未匯出" };
  if (def.kind === "multi") {
    if (!Array.isArray(raw)) return { value: null, reason: "格式不正確" };
    const options = def.options ?? [];
    const kept: string[] = [];
    const dropped: string[] = [];
    for (const rawX of raw) {
      // Engine key for 烏雲蓋頂 is dark_cloud; earlier saved strategies may
      // carry the dark_cloud_cover alias.
      const x = rawX === "dark_cloud_cover" ? "dark_cloud" : rawX;
      if (typeof x !== "string" || !options.some(([k]) => k === x)) {
        dropped.push(String(x));
      } else if (effectiveAbsent(def, absent)?.includes(x)) {
        dropped.push(`${options.find(([k]) => k === x)?.[1] ?? x}（本次快照未出現）`);
      } else if (def.disabledOptions?.[x]) {
        dropped.push(`${options.find(([k]) => k === x)?.[1] ?? x}（不可選）`);
      } else if (!kept.includes(x)) {
        kept.push(x);
      }
    }
    if (kept.length === 0) {
      return { value: null, reason: dropped.length ? dropped.join("、") : "未選任何選項" };
    }
    kept.sort((a, b) =>
      options.findIndex(([k]) => k === a) - options.findIndex(([k]) => k === b));
    return {
      value: kept,
      reason: dropped.length ? `已略過 ${dropped.join("、")}` : undefined,
    };
  }
  if (def.kind === "tri") {
    if (typeof raw !== "string" || !TRI.some(([k]) => k === raw)) {
      return { value: null, reason: "格式不正確" };
    }
    const disabled = def.disabledOptions?.[raw];
    if (disabled) return { value: null, reason: disabled };
    return { value: raw };
  }
  if (def.kind === "range") {
    if (!Array.isArray(raw) || raw.length !== 2 ||
        raw.some((x) => typeof x !== "number" || !Number.isFinite(x))) {
      return { value: null, reason: "格式不正確" };
    }
    const lo = clamp(Math.min(raw[0] as number, raw[1] as number), def.min ?? -Infinity, def.max ?? Infinity);
    const hi = clamp(Math.max(raw[0] as number, raw[1] as number), def.min ?? -Infinity, def.max ?? Infinity);
    return { value: [roundToStep(lo, def.step ?? 1), roundToStep(hi, def.step ?? 1)] };
  }
  if (typeof raw !== "number" || !Number.isFinite(raw)) {
    return { value: null, reason: "格式不正確" };
  }
  const clamped = clamp(raw, def.min ?? -Infinity, def.max ?? Infinity);
  return { value: roundToStep(clamped, def.step ?? 1) };
}
export function normalizeConds(
  raw: Record<string, unknown>, absent?: AbsentMap,
): { conds: Record<string, CondValue>; dropped: DroppedCond[] } {
  const conds: Record<string, CondValue> = {};
  const dropped: DroppedCond[] = [];
  // Deterministic: registry order first, then unknown ids alphabetically.
  const ids = [
    ...COND_DEFS.map((d) => d.id).filter((id) => id in raw),
    ...Object.keys(raw).filter((id) => !COND_BY_ID.has(id)).sort(),
  ];
  for (const id of ids) {
    const def = COND_BY_ID.get(id);
    if (!def) {
      dropped.push({ condId: id, reason: "未知條件" });
      continue;
    }
    const { value, reason } = normalizeValue(def, raw[id], absent);
    if (value === null) dropped.push({ condId: id, reason: reason ?? "無效" });
    else {
      conds[id] = value;
      if (reason) dropped.push({ condId: id, reason });
    }
  }
  return { conds, dropped };
}
const condOrder = (id: string) => {
  const i = COND_DEFS.findIndex((d) => d.id === id);
  return i === -1 ? COND_DEFS.length : i;
};
export function sortedCondEntries(conds: CondState): [string, CondEntry][] {
  return Object.entries(conds).sort(
    ([a], [b]) => condOrder(a) - condOrder(b) || a.localeCompare(b));
}
/** Live preview count: exactly the evaluator the result list uses. */
export function previewCount(
  rows: Stock[], conds: CondState, id: string, value: CondValue,
  absent?: AbsentMap,
): number {
  const def = COND_BY_ID.get(id);
  const normalized = def ? normalizeValue(def, value, absent).value : null;
  if (normalized === null) return evalConds(rows, conds).length;
  return evalConds(rows, {
    ...conds, [id]: { value: normalized, source: "manual" },
  }).length;
}

export function evalCond(s: Stock, id: string, v: CondValue): boolean {
  const def = COND_BY_ID.get(id);
  // Execution contract: unknown / unavailable （未匯出） conditions are
  // dropped at ingestion; if one ever reaches the evaluator it is skipped
  // rather than silently zeroing the result set.
  if (!def || !def.available) return true;
  if (def.test) return def.test(s, v);
  if (!def.get) return false;
  const x = def.get(s);
  if (x === null || !Number.isFinite(x)) return false;
  if (Array.isArray(v)) {
    const [lo, hi] = v as [number, number];
    return x >= lo && x <= hi;
  }
  const n = v as number;
  return def.kind === "max" ? x <= n : x >= n;
}
export function evalConds(rows: Stock[], conds: CondState): Stock[] {
  const entries = sortedCondEntries(conds);
  if (entries.length === 0) return rows;
  const grouped = new Set<string>();
  for (const g of COND_GROUPS) {
    const present = entries.filter(([id]) => g.condIds.includes(id));
    if (present.length > 0) for (const [id] of present) grouped.add(id);
  }
  return rows.filter((s) =>
    entries.every(([id, e]) => grouped.has(id) || evalCond(s, id, e.value)) &&
    COND_GROUPS.every((g) => {
      const present = entries.filter(([id]) => g.condIds.includes(id));
      return present.length === 0 ||
        groupEvaluation(s, g, present).state === "pass";
    }));
}

// ---- Four-state evaluation (v2.1 core, mirrors engine
// screener/core/evaluator.py): pass / fail / unknown （待補， data missing)
// / na （不適用， condition does not apply to this stock). Unknown never
// silently passes: a stock is in the result list iff every condition is
// pass, exactly as evalConds decides; the other three states are counted
// and shown with their denominator instead of vanishing.
export type CondState4 = "pass" | "fail" | "unknown" | "na";
export const COND_STATE4_ZH: Record<CondState4, string> = {
  pass: "通過", fail: "不符合", unknown: "待補", na: "不適用",
};

/** AND truth table from the engine core: fail > unknown > na > pass;
    an empty (or all-optional-na) set is na, never pass. */
export function evaluateAnd(
  items: { state: CondState4; required?: boolean }[],
): CondState4 {
  const vals = items
    .filter((i) => i.required !== false || i.state !== "na")
    .map((i) => i.state);
  if (vals.length === 0) return "na";
  if (vals.includes("fail")) return "fail";
  if (vals.includes("unknown")) return "unknown";
  if (vals.includes("na")) return "na";
  return "pass";
}

const triZh = (v: string) =>
  v === "pass" ? "通過"
    : v === "fail" ? "不符合"
    : v === "not_applicable" ? "不適用" : "待補";
const optZh = (def: CondDef, key: string) =>
  def.options?.find(([k]) => k === key)?.[1] ?? key;

/** Human-readable observed value for test-based (multi/tri) conditions;
    null means the underlying data is missing for this stock. */
function observedOf(def: CondDef, s: Stock): string | null {
  const id = def.id;
  if (id === "min_status") return triZh(s.minervini.status);
  if (id.startsWith("min_")) return triZh(s.minervini.rules[id.slice(4)] ?? "unknown");
  if (id.startsWith("can_")) return triZh(s.canSlim.rules[id.slice(4)] ?? "unknown");
  switch (id) {
    case "rs_ranked": return s.rs ? `已排名 RS ${s.rs.rating}` : "未排名（歷史不足）";
    case "vs_sma50":
      return s.candle.macroTrend === null ? null
        : optZh(def, s.candle.macroTrend);
    case "can_group": return s.canSlim.group;
    case "eps_a_rising": {
      const a = s.canSlim.evidence.A?.annualEps;
      if (!a || a.length < 2) return null;
      return a.every((x, i) => i === 0 || x > (a[i - 1] ?? Infinity))
        ? "逐年上升" : "非逐年上升";
    }
    case "catalyst_8k":
      return s.catalystProxy.recent8k
        ? `有申報${s.catalystProxy.latest ? `（${s.catalystProxy.latest.filingDate}）` : ""}`
        : "無申報";
    case "i_shadow": {
      const sh = s.sec13f.iShadow;
      const label = optZh(def, sh.outcome);
      if (sh.h0 === null || sh.h1 === null) return `${label}（無 CUSIP/FIGI 對照）`;
      const delta = sh.delta === null ? "增減不顯示（artifact）"
        : `增減 ${sh.delta >= 0 ? "+" : ""}${sh.delta}／需 ≥${sh.requiredGain}`;
      return `${label}（H0 ${sh.h0} → H1 ${sh.h1}，${delta}）`;
    }
    case "pinned_broadening":
      return s.pinned.broadening.outcome === "unknown"
        ? "未知（artifact／無對照）"
        : `${optZh(def, s.pinned.broadening.outcome)}（增減 ${(s.pinned.broadening.value ?? 0) >= 0 ? "+" : ""}${s.pinned.broadening.value ?? "—"}）`;
    case "chart_type":
    case "chart_status":
    case "chart_dir": {
      const pats = chartPats(s);
      if (pats.length === 0) return null;
      return pats.map((p) => id === "chart_type" ? p.nameZh
        : id === "chart_status"
          ? (p.extended && p.status === "confirmed" ? "已延伸" : optZh(def, p.status))
          : optZh(def, p.direction)).join("、");
    }
    case "multiple_pattern": {
      const parts: string[] = [];
      if (s.structure.multipleTop) {
        parts.push(`多重頂 ${s.structure.multipleTop.level}（${s.structure.multipleTop.touches}次觸碰）`);
      }
      if (s.structure.multipleBottom) {
        parts.push(`多重底 ${s.structure.multipleBottom.level}（${s.structure.multipleBottom.touches}次觸碰）`);
      }
      return parts.length ? parts.join("、") : "無多重頂／底（pilot定義）";
    }
    case "channel_dir":
      return s.structure.channel === null ? null
        : `${optZh(def, s.structure.channel.direction)}（斜率 ${s.structure.channel.slopePctPer20}%/20日）`;
    case "sr_zone": {
      const sr = s.structure.sr;
      const parts: string[] = [];
      if (sr.support) parts.push(`支撐 ${sr.support.low}–${sr.support.high}（${sr.support.distPct}%）`);
      if (sr.resistance) parts.push(`阻力 ${sr.resistance.low}–${sr.resistance.high}（+${sr.resistance.distPct}%）`);
      if (sr.atPrice) parts.push("現價在區內");
      return parts.length ? parts.join("；") : "無 S/R 區";
    }
    case "trendline":
      return s.structure.trendlines.length === 0 ? null
        : s.structure.trendlines.map((t) =>
            `${t.kind === "resistance" ? "TL Resistance" : "TL Support"} ${t.direction === "up" ? "上升" : t.direction === "down" ? "下降" : "橫行"}（投影距 ${t.distPct}%）`,
          ).join("；");
    case "ps_type":
    case "ps_status":
    case "ps_direction":
    case "ps_timeframe": {
      const es = psEntries(s);
      if (es.length === 0) return null;
      const seen = [...new Set(es.map((e) =>
        id === "ps_type" ? psNameZh(e.pattern)
          : id === "ps_status" ? (PS_STATUS_ZH[e.status5] ?? e.status5)
          : id === "ps_timeframe" ? (PS_TIMEFRAME_ZH[e.timeframe] ?? e.timeframe)
          : optZh(def, e.direction)))];
      return seen.join("、");
    }
    case "ps_dist": {
      const es = psEntries(s).filter((e) => e.distPct !== null);
      if (es.length === 0) return null;
      return es.map((e) => `${psNameZh(e.pattern)} ${e.distPct}%`).join("、");
    }
    case "pat_type": return s.pat.pattern ?? "無形態";
    case "pat_state": return optZh(def,
      s.pat.state === "weak" ? "weak_breakout"
        : s.pat.state === "confirmed" ? "confirmed_breakout" : s.pat.state);
    case "pat_trend_ok":
      return s.pat.trendOk === null ? null : s.pat.trendOk ? "處上升趨勢" : "未處上升趨勢";
    case "s_mode":
      return (["base_high", "pattern", "recent_breakout"] as const)
        .map((k) => `${optZh(def, k)}：${triZh(s.sModes[k].status)}`).join("；");
    case "sector": return SECTOR_ZH[s.sector] ?? s.sector;
    case "index_member": return s.indices.join("／");
    default:
      if (id.startsWith("candle_")) {
        if (s.candle.signals.length === 0) return null;
        return s.candle.signals.map((g) => g.nameZh).join("、");
      }
      return null;
  }
}

/** Conditions that are not applicable (rather than failed) when the
    underlying structure is absent for a stock. */
function isNotApplicable(def: CondDef, s: Stock): boolean {
  if (def.id === "channel_dir") return s.structure.channel === null;
  if (def.id === "trendline") return s.structure.trendlines.length === 0;
  if (def.id === "sr_support_dist") return s.structure.sr.support === null;
  if (def.id === "sr_resistance_dist") return s.structure.sr.resistance === null;
  if (def.id.startsWith("chart_")) return chartPats(s).length === 0;
  if (def.id.startsWith("candle_") && def.kind === "multi") {
    return s.candle.signals.length === 0;
  }
  if (["vcp_count", "vcp_first_depth", "vcp_last_depth"].includes(def.id)) {
    return s.pat.pattern !== "VCP";
  }
  if (def.id === "chart_dist" || def.id === "chart_target_dist") {
    return s.chartPat.primary === null;
  }
  if (def.id.startsWith("ps_")) return psEntries(s).length === 0;
  return false;
}

export interface CondDetail {
  id: string;
  label: string;
  state: CondState4;
  observed: string;
  threshold: string;
  source: string;
}

/** Per-condition four-state detail. Invariant: state === "pass" iff
    evalCond(s, id, v) is true, so counts and the result list agree. */
export function evalCondDetail(s: Stock, id: string, v: CondValue): CondDetail {
  const def = COND_BY_ID.get(id);
  if (!def || !def.available) {
    return {
      id, label: def?.label ?? id, state: "na",
      observed: "本次快照未匯出", threshold: def?.fmt(v) ?? String(v),
      source: "manual",
    };
  }
  const threshold = def.fmt(v);
  if (def.get) {
    const x = def.get(s);
    if (x === null || !Number.isFinite(x)) {
      return {
        id, label: def.label, state: isNotApplicable(def, s) ? "na" : "unknown",
        observed: isNotApplicable(def, s) ? "不適用（無此結構）" : "待補（無數據）",
        threshold, source: "manual",
      };
    }
    const shown = Math.abs(x) >= 100 ? x.toFixed(0) : x.toFixed(2).replace(/\.?0+$/, "");
    return {
      id, label: def.label,
      state: evalCond(s, id, v) ? "pass" : "fail",
      observed: `${shown}${def.unit ?? ""}`, threshold, source: "manual",
    };
  }
  const observed = observedOf(def, s);
  if (evalCond(s, id, v)) {
    return {
      id, label: def.label, state: "pass",
      observed: observed ?? "—", threshold, source: "manual",
    };
  }
  if (isNotApplicable(def, s)) {
    return {
      id, label: def.label, state: "na",
      observed: "不適用（無此結構）", threshold, source: "manual",
    };
  }
  if (observed === null || observed === "待補") {
    return {
      id, label: def.label, state: "unknown",
      observed: "待補（無數據）", threshold, source: "manual",
    };
  }
  if (observed === "不適用") {
    return { id, label: def.label, state: "na", observed, threshold, source: "manual" };
  }
  if (def.id === "i_shadow" && s.sec13f.iShadow.outcome === "not_applicable") {
    return { id, label: def.label, state: "na", observed, threshold, source: "manual" };
  }
  if (def.id === "i_shadow" && s.sec13f.iShadow.outcome === "unknown") {
    // Unknown evidence is 待補, never a fail, unless the user
    // explicitly selected unknown (handled by the pass branch above).
    return { id, label: def.label, state: "unknown", observed, threshold, source: "manual" };
  }
  if (def.id === "pinned_broadening" && s.pinned.broadening.outcome === "unknown") {
    return { id, label: def.label, state: "unknown", observed, threshold, source: "manual" };
  }
  if (def.id === "s_mode") {
    const selected = Array.isArray(v) ? (v as string[]) : [];
    const anyUnknown = (["base_high", "pattern", "recent_breakout"] as const)
      .some((k) => selected.includes(k) && s.sModes[k].status === "unknown");
    if (anyUnknown) {
      return { id, label: def.label, state: "unknown", observed, threshold, source: "manual" };
    }
  }
  return { id, label: def.label, state: "fail", observed, threshold, source: "manual" };
}


// ---- Grouped same-instance conditions ----
// Pattern/candle conditions describe ONE instance (a chart pattern, a
// candlestick signal, the VCP/cup setup, a Pattern Scan entry). When
// several conditions from a group are set, a single instance must
// satisfy all of them together: type from one pattern + status from
// another (or bias from one candle + strength from another) never
// matches. Why-matched names the matched instance. Instance test
// results are four-state: true / false / "unknown" (data missing on
// that instance, e.g. RR null) / "na" (condition does not apply to
// that instance, e.g. VCP depth on a cup). Group state is the OR over
// instances: pass > unknown > na (all instances na) > fail.
type InstResult = boolean | "unknown" | "na";
interface GroupInstance {
  label: string;
  test: (condId: string, v: CondValue) => InstResult;
}
interface CondGroup {
  id: string;
  label: string;
  condIds: string[];
  instances: (s: Stock) => GroupInstance[];
  emptyState: (s: Stock) => CondState4;
  emptyObserved: string;
}
const inRange = (v: CondValue, x: number | null): InstResult => {
  if (x === null || !Number.isFinite(x)) return "unknown";
  const [lo, hi] = v as [number, number];
  return x >= lo && x <= hi;
};
const dirZh = (d: string) =>
  d === "bullish" ? "看漲" : d === "bearish" ? "看跌" : "中性";

export const COND_GROUPS: CondGroup[] = [
  {
    id: "chart", label: "圖表形態",
    condIds: ["chart_type", "chart_status", "chart_dir",
      "chart_dist", "chart_target_dist"],
    emptyState: () => "na",
    emptyObserved: "不適用（無圖表形態）",
    instances: (s) => chartPats(s).map((pat) => ({
      label: `${pat.nameZh}（${pat.extended && pat.status === "confirmed" ? "已延伸" : pat.statusLabel}・${dirZh(pat.direction)}）`,
      test: (id, v) => {
        switch (id) {
          case "chart_type": return inMulti(v, pat.pattern);
          case "chart_status":
            return inMulti(v,
              pat.extended && pat.status === "confirmed" ? "extended" : pat.status);
          case "chart_dir": return inMulti(v, pat.direction);
          case "chart_dist": return inRange(v, pat.distPct);
          case "chart_target_dist":
            return pat.target === null || s.close <= 0
              ? "unknown"
              : inRange(v, (pat.target / s.close - 1) * 100);
          default: return false;
        }
      },
    })),
  },
  {
    id: "candle", label: "燭台",
    condIds: ["candle_type", "candle_bias", "candle_dir",
      "candle_short_trend", "candle_macro_trend", "candle_strength",
      "candle_confirm", "candle_vol_confirm", "candle_near_key",
      "candle_bars_ago"],
    emptyState: () => "na",
    emptyObserved: "不適用（近3日無燭台訊號）",
    instances: (s) => s.candle.signals.map((g) => ({
      label: `${g.nameZh}（${g.barsAgo}日前・${g.strength}星・${dirZh(g.bias)}）`,
      test: (id, v) => {
        switch (id) {
          case "candle_type": return inMulti(v, g.key);
          case "candle_bias": return inMulti(v, g.bias);
          case "candle_dir": return inMulti(v, g.direction);
          case "candle_short_trend": return inMulti(v, g.shortTrend);
          case "candle_macro_trend": return inMulti(v, g.macroTrend);
          case "candle_strength": return g.strength >= (v as number);
          case "candle_confirm":
            return inMulti(v, g.needsConfirm ? "yes" : "no");
          case "candle_vol_confirm":
            return inMulti(v, g.volumeConfirm ? "yes" : "no");
          case "candle_near_key":
            return inMulti(v, g.nearKeyLevel ? "yes" : "no");
          case "candle_bars_ago": return g.barsAgo <= (v as number);
          default: return false;
        }
      },
    })),
  },
  {
    id: "pat", label: "VCP／杯柄",
    condIds: ["pat_type", "pat_state", "pat_dist", "vcp_count",
      "vcp_first_depth", "vcp_last_depth", "pat_trend_ok"],
    emptyState: () => "na",
    emptyObserved: "不適用（無形態）",
    instances: (s) => [{
      label: `${s.pat.pattern ?? "無形態"}（${s.pat.state}）`,
      test: (id, v) => {
        const pat = s.pat;
        switch (id) {
          case "pat_type": {
            const name = pat.pattern ?? "";
            return (inMulti(v, "VCP") && name === "VCP") ||
              (inMulti(v, "CUP") && name.includes("CUP"));
          }
          case "pat_state":
            return inMulti(v, pat.state === "weak" ? "weak_breakout"
              : pat.state === "confirmed" ? "confirmed_breakout" : pat.state);
          case "pat_dist": return inRange(v, pat.distPct);
          case "vcp_count":
            return pat.pattern !== "VCP" ? "na"
              : pat.contractions.length >= (v as number);
          case "vcp_first_depth":
            return pat.pattern !== "VCP" || pat.contractions[0] === undefined
              ? "na" : pat.contractions[0] * 100 <= (v as number);
          case "vcp_last_depth": {
            const c = pat.contractions[pat.contractions.length - 1];
            return pat.pattern !== "VCP" || c === undefined
              ? "na" : c * 100 <= (v as number);
          }
          case "pat_trend_ok":
            return pat.trendOk === null ? "unknown"
              : inMulti(v, pat.trendOk ? "yes" : "no");
          default: return false;
        }
      },
    }],
  },
  {
    id: "ps", label: "統一形態",
    condIds: ["ps_type", "ps_status", "ps_direction", "ps_timeframe",
      "ps_quality", "ps_rr", "ps_dist"],
    emptyState: (s) =>
      s.patternScan.unknownReason === "not_in_pattern_scan"
        ? "unknown" : "na",
    emptyObserved: "不適用（無統一形態實例）",
    instances: (s) => psEntries(s).map((e) => ({
      label: `${psNameZh(e.pattern)}（${PS_TIMEFRAME_ZH[e.timeframe] ?? e.timeframe}・${PS_STATUS_ZH[e.status5] ?? e.status5}・${dirZh(e.direction)}・質素${e.quality}${e.rr !== null ? `・RR ${e.rr}` : "・RR待補"}）`,
      test: (id, v) => {
        switch (id) {
          case "ps_type": return inMulti(v, e.pattern);
          case "ps_status": return inMulti(v, e.status5);
          case "ps_direction": return inMulti(v, e.direction);
          case "ps_timeframe": return inMulti(v, e.timeframe);
          case "ps_quality": return e.quality >= (v as number);
          case "ps_rr":
            return e.rr === null ? "unknown" : e.rr >= (v as number);
          case "ps_dist": return inRange(v, e.distPct);
          default: return false;
        }
      },
    })),
  },
];
const GROUP_BY_COND = new Map<string, CondGroup>();
for (const g of COND_GROUPS) for (const id of g.condIds) GROUP_BY_COND.set(id, g);

interface GroupEvaluation {
  state: CondState4;
  /** Instance that matched (pass) or best candidate (unknown). */
  instance?: GroupInstance;
  /** Per-condition result on `instance`. */
  perCond: Map<string, InstResult>;
  instances: GroupInstance[];
}
function groupEvaluation(
  s: Stock, g: CondGroup, present: [string, CondEntry][],
): GroupEvaluation {
  const instances = g.instances(s);
  if (instances.length === 0) {
    return { state: g.emptyState(s), perCond: new Map(), instances };
  }
  let best: GroupEvaluation | null = null;
  const rank: Record<CondState4, number> = {
    pass: 3, unknown: 2, na: 1, fail: 0,
  };
  for (const inst of instances) {
    const perCond = new Map<string, InstResult>();
    for (const [id, e] of present) perCond.set(id, inst.test(id, e.value));
    const vals = [...perCond.values()];
    const state: CondState4 = vals.every((x) => x === true) ? "pass"
      : vals.includes(false) ? "fail"
      : vals.includes("unknown") ? "unknown" : "na";
    if (!best || rank[state] > rank[best.state]) {
      best = { state, instance: inst, perCond, instances };
      if (state === "pass") break;
    }
  }
  return best as GroupEvaluation;
}

/** Why-matched rows for one stock under the current condition set.
    Grouped conditions share one matched instance (named in observed);
    when no single instance satisfies the group, each row says so
    instead of borrowing a hit from a different instance. */
export function whyMatched(s: Stock, conds: CondState): CondDetail[] {
  const entries = sortedCondEntries(conds);
  const groupDetails = new Map<string, CondDetail>();
  for (const g of COND_GROUPS) {
    const present = entries.filter(([id]) => g.condIds.includes(id));
    if (present.length === 0) continue;
    const ev = groupEvaluation(s, g, present);
    for (const [id, e] of present) {
      const def = COND_BY_ID.get(id) as CondDef;
      const threshold = def.fmt(e.value);
      let detail: CondDetail;
      if (ev.state === "pass" && ev.instance) {
        detail = {
          id, label: def.label, state: "pass",
          observed: `同一實例：${ev.instance.label}`,
          threshold, source: "manual",
        };
      } else if (ev.instances.length === 0) {
        detail = {
          id, label: def.label, state: ev.state,
          observed: ev.state === "unknown"
            ? "待補（未納入形態掃描）" : g.emptyObserved,
          threshold, source: "manual",
        };
      } else if (ev.state === "unknown" && ev.instance) {
        const mine = ev.perCond.get(id);
        detail = {
          id, label: def.label,
          state: mine === "unknown" ? "unknown" : mine === "na" ? "na" : "pass",
          observed: mine === "unknown"
            ? `待補：${ev.instance.label}（此項數據未知）`
            : `候選實例：${ev.instance.label}`,
          threshold, source: "manual",
        };
      } else if (ev.state === "na" && ev.instance) {
        detail = {
          id, label: def.label, state: "na",
          observed: `不適用：${ev.instance.label}`,
          threshold, source: "manual",
        };
      } else {
        // Fail: distinguish "this item hits on some other instance"
        // (cross-instance borrowing would have passed) from no hit.
        const solo = ev.instances.find(
          (inst) => inst.test(id, e.value) === true);
        const soloUnknown = !solo && ev.instances.some(
          (inst) => inst.test(id, e.value) === "unknown");
        const soloNa = !solo && !soloUnknown && ev.instances.every(
          (inst) => inst.test(id, e.value) === "na");
        detail = {
          id, label: def.label,
          state: solo ? "fail" : soloUnknown ? "unknown" : soloNa ? "na" : "fail",
          observed: solo
            ? `無同一${g.label}實例同時符合全部條件（此項命中於：${solo.label}）`
            : soloUnknown
              ? `待補（${g.label}實例此項數據未知）`
              : soloNa
                ? `不適用（${g.label}實例無此結構）`
                : `無${g.label}實例符合此項（共 ${ev.instances.length} 個實例）`,
          threshold, source: "manual",
        };
      }
      groupDetails.set(id, detail);
    }
  }
  return entries.map(([id, e]) => ({
    ...(groupDetails.get(id) ?? evalCondDetail(s, id, e.value)),
    source: e.sourceName ?? e.source,
  }));
}

export interface FourStateCounts {
  pass: number; fail: number; unknown: number; na: number;
  denominator: number;
}

/** Overall AND state per stock over the whole pool. pass equals
    evalConds(rows, conds).length; the four counts sum to denominator. */
export function fourStateCounts(rows: Stock[], conds: CondState): FourStateCounts {
  const counts: FourStateCounts = {
    pass: 0, fail: 0, unknown: 0, na: 0, denominator: rows.length,
  };
  for (const s of rows) {
    // Same grouped why-matched states the drawer shows, so counts,
    // drawer and result list can never disagree.
    const state = evaluateAnd(whyMatched(s, conds).map((d) => ({
      state: d.state, required: true,
    })));
    counts[state] += 1;
  }
  return counts;
}
const sameValue = (a: CondValue, b: CondValue) =>
  JSON.stringify(a) === JSON.stringify(b);

// ---- Presets: pure condition arrays, zero preset-only logic ----
export interface Preset {
  id: string;
  name: string;
  desc: string;
  conds: Record<string, CondValue>;
}
export const PRESETS: Preset[] = [
  { id: "preset-leader", name: "領漲強勢主升", desc: "RS ≥ 85 ＋ Minervini 8/8",
    conds: { rs_rating: 85, min_passed: 8 } },
  { id: "preset-earnings", name: "強勢＋盈利共振", desc: "RS ≥ 80 ＋ C、A 通過",
    conds: { rs_rating: 80, can_C: "pass", can_A: "pass" } },
  { id: "preset-near-pivot", name: "即將突破觀察", desc: "距50日樞紐 −3%~0% ＋ RS ≥ 70",
    conds: { pivot_dist50: [-3, 0], rs_rating: 70 } },
  { id: "preset-confirmed", name: "形態確認突破", desc: "看漲圖表形態已確認（未延伸）",
    conds: { chart_status: ["confirmed"], chart_dir: ["bullish"] } },
  { id: "preset-reversal", name: "多頭回調反轉K", desc: "看漲燭台 ≥2星 ＋ 宏觀上升",
    conds: { candle_bias: ["bullish"], candle_strength: 2, candle_macro_trend: ["up"] } },
  { id: "preset-tech", name: "科技高流動動能", desc: "資訊科技 ＋ 成交額 ≥500M ＋ RS ≥ 75 ＋ 量比 ≥1.2×",
    conds: { sector: ["Information Technology"], dollar_vol: 500, rs_rating: 75, vol_ratio: 1.2 } },
];

// ---- Overview shortcut tiles: ONE definition per tile. The tile count
// shown on 總覽 and the conditions injected on tap both come from this
// table (count = evalConds over the normalized conds), so the two can
// never diverge — including latent cases the current snapshot does not
// exercise (VCP "weak" state, pivot distance exactly 0, CUP with zero
// hits). Injection still UNION-merges into existing conditions.
export type OverviewShortcut =
  | "minervini" | "canSlim" | "vcp" | "cup" | "nearPivot" | "cross"
  | "patternActive";
export const OVERVIEW_SHORTCUTS: Record<
  OverviewShortcut,
  { name: string; conds: Record<string, CondValue> }
> = {
  minervini: {
    name: "總覽捷徑：趨勢模版 Minervini 8/8",
    conds: { min_passed: 8 },
  },
  canSlim: {
    name: "總覽捷徑：CAN SLIM 完整通過",
    conds: { can_group: ["完整通過"] },
  },
  vcp: {
    name: "總覽捷徑：波動收縮 VCP",
    conds: {
      pat_type: ["VCP"],
      pat_state: ["candidate", "weak_breakout", "confirmed_breakout"],
    },
  },
  cup: {
    name: "總覽捷徑：杯柄型態候選",
    conds: { pat_type: ["CUP"], pat_state: ["candidate"] },
  },
  nearPivot: {
    name: "總覽捷徑：接近樞紐（距50日樞紐 −3%~0%）",
    conds: { pivot_dist50: [-3, 0] },
  },
  cross: {
    name: "總覽捷徑：Minervini＋C/A/L 交叉",
    conds: { min_passed: 8, can_C: "pass", can_A: "pass", can_L: "pass" },
  },
  patternActive: {
    name: "總覽捷徑：形態候選／突破",
    conds: { pat_state: ["candidate", "weak_breakout", "confirmed_breakout"] },
  },
};
/** Tile count = exactly what tapping the tile injects (standalone,
 *  before UNION-merge with any conditions already set). */
export function overviewShortcutCount(
  rows: Stock[],
  kind: OverviewShortcut,
): number {
  const { conds } = normalizeConds(OVERVIEW_SHORTCUTS[kind].conds);
  return evalConds(
    rows,
    Object.fromEntries(
      Object.entries(conds).map(([id, value]) => [
        id,
        { value, source: "shortcut-overview" },
      ]),
    ),
  ).length;
}

export type RevokeOutcome =
  | "restored" | "removed"
  | "skipped-manual" | "skipped-superseded" | "already-removed";
export const REVOKE_OUTCOME_ZH: Record<RevokeOutcome, string> = {
  restored: "已還原",
  removed: "已移除",
  "skipped-manual": "未還原 · 其後已手動修改",
  "skipped-superseded": "未還原 · 已被後續套用覆蓋",
  "already-removed": "未還原 · 條件已被移除",
};
export interface Conflict {
  condId: string;
  oldValue: CondValue;
  oldSource: string;
  oldSourceName?: string;
  oldOperationId?: string;
  newValue: CondValue;
  /** Actual outcome once a revoke was attempted; never claimed early. */
  outcome?: RevokeOutcome;
}
export interface ApplyRecord {
  operationId: string;
  presetId: string;
  presetName: string;
  added: string[];
  /** Already present with the identical value: provenance untouched. */
  matched: string[];
  conflicts: Conflict[];
  /** Conditions normalization refused, with reasons （未匯出/未出現/不可選）. */
  dropped: DroppedCond[];
  /** Values as injected, for the ownership guard on revoke. */
  injected: Record<string, CondValue>;
  addedOutcomes: Record<string, RevokeOutcome>;
  at: number;
}

/**
 * UNION merge (presets, saved strategies and overview/sector shortcuts all
 * use this): add unconfigured, retain existing, same-condition conflict is
 * last-write-wins. An identical existing value keeps its original
 * attribution/ownership (recorded as matched, not adopted).
 */
export function injectConds(
  conds: CondState,
  plain: Record<string, CondValue>,
  source: { id: string; name: string },
  absent?: AbsentMap,
): { next: CondState; record: ApplyRecord } {
  const { conds: normalized, dropped } = normalizeConds(plain, absent);
  const operationId = newOperationId("apply");
  const next: CondState = { ...conds };
  const record: ApplyRecord = {
    operationId, presetId: source.id, presetName: source.name,
    added: [], matched: [], conflicts: [], dropped,
    injected: {}, addedOutcomes: {}, at: Date.now(),
  };
  for (const id of Object.keys(normalized).sort(
    (a, b) => condOrder(a) - condOrder(b))) {
    const value = normalized[id] as CondValue;
    const cur = next[id];
    record.injected[id] = value;
    if (!cur) {
      next[id] = { value, source: source.id, sourceName: source.name, operationId };
      record.added.push(id);
    } else if (!sameValue(cur.value, value)) {
      record.conflicts.push({
        condId: id, oldValue: cur.value, oldSource: cur.source,
        oldSourceName: cur.sourceName, oldOperationId: cur.operationId,
        newValue: value,
      });
      next[id] = { value, source: source.id, sourceName: source.name, operationId };
    } else {
      record.matched.push(id);
    }
  }
  return { next, record };
}
export function applyPreset(
  conds: CondState, preset: Preset, absent?: AbsentMap,
): { next: CondState; record: ApplyRecord } {
  return injectConds(
    conds, preset.conds, { id: preset.id, name: preset.name }, absent);
}

/**
 * Revoke one conflict (restore old value) or the whole application (also
 * remove added). Ownership guard: only entries still owned by this
 * operation are touched; anything a later manual commit or application
 * rewrote is reported with its actual outcome, never as 已還原.
 */
export function revokeApplication(
  conds: CondState, record: ApplyRecord, onlyCondId?: string,
): { next: CondState; record: ApplyRecord; outcomes: Record<string, RevokeOutcome> } {
  const next: CondState = { ...conds };
  const outcomes: Record<string, RevokeOutcome> = {};
  const guard = (id: string): RevokeOutcome | null => {
    const cur = next[id];
    if (!cur) return "already-removed";
    if (cur.operationId !== record.operationId) {
      return cur.source === "manual" ? "skipped-manual" : "skipped-superseded";
    }
    const injected = record.injected[id];
    if (injected === undefined || !sameValue(cur.value, injected)) {
      return "skipped-manual";
    }
    return null;
  };
  const conflicts = record.conflicts.map((c) => {
    if (onlyCondId && c.condId !== onlyCondId) return c;
    if (c.outcome === "restored") return c;
    const blocked = guard(c.condId);
    if (blocked) {
      outcomes[c.condId] = blocked;
      return { ...c, outcome: blocked };
    }
    next[c.condId] = {
      value: c.oldValue, source: c.oldSource,
      sourceName: c.oldSourceName, operationId: c.oldOperationId,
    };
    outcomes[c.condId] = "restored";
    return { ...c, outcome: "restored" as RevokeOutcome };
  });
  const addedOutcomes = { ...record.addedOutcomes };
  if (!onlyCondId) {
    for (const id of record.added) {
      if (addedOutcomes[id] === "removed") continue;
      const blocked = guard(id);
      if (blocked) {
        outcomes[id] = blocked;
        addedOutcomes[id] = blocked;
      } else {
        delete next[id];
        outcomes[id] = "removed";
        addedOutcomes[id] = "removed";
      }
    }
  }
  return { next, record: { ...record, conflicts, addedOutcomes }, outcomes };
}

/** True when every item of the record has reached a final outcome. */
export function recordResolved(record: ApplyRecord): boolean {
  return record.conflicts.every((c) => c.outcome !== undefined) &&
    record.added.every((id) => record.addedOutcomes[id] !== undefined);
}

export type PresetState = "none" | "applied" | "matching" | "partial" | "modified";
/**
 * Card state separates matching (values equal, whoever wrote them) from
 * provenance (this preset injected them): 已套用 requires both, 已符合 is
 * matching without provenance, 部分被覆蓋/已修改 describe provenance that
 * no longer fully matches. Derived from state, never stored.
 */
export function presetState(
  conds: CondState, preset: Preset, absent?: AbsentMap,
): PresetState {
  const { conds: want } = normalizeConds(preset.conds, absent);
  const ids = Object.keys(want);
  if (ids.length === 0) return "none";
  const matches = (id: string) => {
    const cur = conds[id];
    const w = want[id];
    return cur !== undefined && w !== undefined && sameValue(cur.value, w);
  };
  const mine = ids.filter((id) => conds[id]?.source === preset.id);
  const matchingCount = ids.filter(matches).length;
  if (matchingCount === ids.length) {
    return mine.length === ids.length ? "applied" : "matching";
  }
  if (mine.length === 0) return "none";
  const mineExact = mine.filter(matches).length;
  if (mineExact < mine.length) return "modified";
  return "partial";
}

// ---- Saved custom strategies (localStorage, cap 12, JSON export/import) ----
interface SavedStrategy {
  id: string;
  name: string;
  conds: Record<string, CondValue>;
}
const LS_KEY = "stock-screener-strategies-v1";
const LS_CAP = 12;
function loadSaved(): SavedStrategy[] {
  try {
    const raw = localStorage.getItem(LS_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    if (!Array.isArray(parsed)) return [];
    const out: SavedStrategy[] = [];
    const seen = new Set<string>();
    for (const x of parsed) {
      if (typeof x !== "object" || x === null) continue;
      const o = x as Record<string, unknown>;
      if (typeof o["id"] !== "string" || typeof o["name"] !== "string" ||
          typeof o["conds"] !== "object" || !o["conds"]) continue;
      const { conds } = normalizeConds(o["conds"] as Record<string, unknown>);
      if (Object.keys(conds).length === 0) continue;
      let id = o["id"];
      if (seen.has(id)) id = newOperationId("saved");
      seen.add(id);
      out.push({ id, name: (o["name"] as string).slice(0, 40), conds });
      if (out.length >= LS_CAP) break;
    }
    return out;
  } catch {
    return [];
  }
}
/** Import capacity plan: overflow is reviewed explicitly, never truncated. */
export function importPlan(existing: number, incoming: number) {
  const capacity = Math.max(0, LS_CAP - existing);
  return { capacity, overflow: Math.max(0, incoming - capacity), fits: incoming <= capacity };
}
export interface ImportReview {
  incoming: SavedStrategy[];
  invalid: { name: string; reason: string }[];
}
const chipCls =
  "inline-flex min-h-9 max-w-full items-center gap-1 rounded-full border border-[var(--accent)] bg-[var(--accent-soft)] py-1 pl-3 pr-1 text-[12.5px] font-bold text-[var(--accent)]";

export function ScreenerPanel({
  rows, conds, onConds, resultCount, history, onHistory,
}: {
  rows: Stock[];
  conds: CondState;
  onConds: (next: CondState) => void;
  resultCount: number;
  /** Recent Changes: every application, newest first (owned by App so
      overview/sector shortcuts land here too). */
  history: ApplyRecord[];
  onHistory: (next: ApplyRecord[]) => void;
}) {
  const [mode, setMode] = useState<"preset" | "custom">("preset");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [dismissedOp, setDismissedOp] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [historyOpen, setHistoryOpen] = useState(false);
  const [saved, setSaved] = useState<SavedStrategy[]>(loadSaved);
  const [saveOpen, setSaveOpen] = useState(false);
  const [saveName, setSaveName] = useState("");
  const [saveError, setSaveError] = useState("");
  const [importNote, setImportNote] = useState("");
  const [pendingImport, setPendingImport] = useState<ImportReview | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // Runtime absent options from the actual rows (phantom-option
  // protection): overrides static lists everywhere below.
  const absent = useMemo(() => runtimeAbsentOptions(rows), [rows]);

  useEffect(() => {
    try { localStorage.setItem(LS_KEY, JSON.stringify(saved)); } catch { /* full/blocked */ }
  }, [saved]);

  // Toast is just the newest Recent Changes entry; stacking another preset
  // or letting a clean toast expire never destroys the revoke window.
  const toast = history[0] && history[0].operationId !== dismissedOp
    ? history[0] : null;
  const toastOp = toast?.operationId;
  const toastClean = toast !== null &&
    toast.conflicts.length === 0 && toast.dropped.length === 0;
  useEffect(() => {
    if (!toastOp || !toastClean) return;
    const t = setTimeout(() => setDismissedOp(toastOp), 4500);
    return () => clearTimeout(t);
  }, [toastOp, toastClean]);

  const apply = (preset: Preset) => {
    const { next, record } = applyPreset(conds, preset, absent);
    onConds(next);
    onHistory([record, ...history].slice(0, 10));
    setDismissedOp(null);
  };
  const outcomeSummary = (outcomes: Record<string, RevokeOutcome>): string => {
    const parts = Object.entries(outcomes).map(([id, o]) =>
      `${COND_BY_ID.get(id)?.label ?? id}：${REVOKE_OUTCOME_ZH[o]}`);
    return parts.length ? parts.join("；") : "無可撤銷項目。";
  };
  const revoke = (record: ApplyRecord, onlyCondId?: string) => {
    const { next, record: updated, outcomes } =
      revokeApplication(conds, record, onlyCondId);
    onConds(next);
    onHistory(history.map((r) =>
      r.operationId === record.operationId ? updated : r));
    setNotes({ ...notes, [record.operationId]: outcomeSummary(outcomes) });
  };

  const setManual = (id: string, value: CondValue) => {
    const def = COND_BY_ID.get(id);
    const normalized = def ? normalizeValue(def, value, absent).value : null;
    if (normalized === null) return;
    onConds({
      ...conds,
      [id]: {
        value: normalized, source: "manual",
        operationId: newOperationId("manual"),
      },
    });
  };
  const removeCond = (id: string) => {
    const next = { ...conds };
    delete next[id];
    onConds(next);
  };

  const saveStrategy = () => {
    const name = saveName.trim();
    if (!name) { setSaveError("請輸入策略名稱。"); return; }
    if (Object.keys(conds).length === 0) { setSaveError("未有任何條件，未能儲存。"); return; }
    if (saved.length >= LS_CAP) { setSaveError(`已達上限 ${LS_CAP} 個，請先刪除舊策略。`); return; }
    const plain: Record<string, CondValue> = {};
    for (const [id, e] of sortedCondEntries(conds)) plain[id] = e.value;
    const { conds: clean, dropped } = normalizeConds(plain, absent);
    if (dropped.length > 0 || Object.keys(clean).length === 0) {
      setSaveError(`有條件未能儲存：${dropped.map((d) => d.reason).join("；")}`);
      return;
    }
    setSaved([...saved, { id: newOperationId("saved"), name, conds: clean }]);
    setSaveOpen(false);
    setSaveName("");
    setSaveError("");
  };
  const exportJson = () => {
    const deterministic = saved.map((x) => ({
      id: x.id, name: x.name,
      conds: Object.fromEntries(
        Object.entries(normalizeConds(x.conds, absent).conds)),
    }));
    const url = URL.createObjectURL(new Blob(
      [JSON.stringify(deterministic, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "stock-screener-strategies.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const importJson = async (file: File) => {
    setImportNote("");
    try {
      const parsed = JSON.parse(await file.text()) as unknown;
      if (!Array.isArray(parsed)) throw new Error("格式不正確（須為策略陣列）");
      const incoming: SavedStrategy[] = [];
      const invalid: ImportReview["invalid"] = [];
      parsed.forEach((x, i) => {
        if (typeof x !== "object" || x === null) {
          invalid.push({ name: `第 ${i + 1} 項`, reason: "格式不正確" });
          return;
        }
        const o = x as Record<string, unknown>;
        const name = typeof o["name"] === "string" && o["name"].trim()
          ? (o["name"] as string).slice(0, 40) : `第 ${i + 1} 項`;
        if (typeof o["name"] !== "string" || typeof o["conds"] !== "object" || !o["conds"]) {
          invalid.push({ name, reason: "缺少名稱或條件" });
          return;
        }
        const { conds: clean, dropped } =
          normalizeConds(o["conds"] as Record<string, unknown>, absent);
        if (Object.keys(clean).length === 0) {
          invalid.push({
            name,
            reason: `無有效條件（${dropped.map((d) =>
              `${COND_BY_ID.get(d.condId)?.label ?? d.condId}：${d.reason}`).join("；")}）`,
          });
          return;
        }
        if (dropped.length > 0) {
          invalid.push({
            name,
            reason: `部分條件已略過（${dropped.map((d) =>
              `${COND_BY_ID.get(d.condId)?.label ?? d.condId}：${d.reason}`).join("；")}），其餘可匯入`,
          });
        }
        incoming.push({ id: newOperationId("saved"), name, conds: clean });
      });
      if (incoming.length === 0) {
        throw new Error(
          `檔案內無有效策略${invalid.length ? `：${invalid.map((x) => `${x.name}（${x.reason}）`).join("；")}` : ""}`);
      }
      const plan = importPlan(saved.length, incoming.length);
      if (plan.fits && invalid.length === 0) {
        setSaved([...saved, ...incoming]);
        setImportNote(`已匯入 ${incoming.length} 個策略（共 ${saved.length + incoming.length}/${LS_CAP}）。`);
      } else {
        // Overflow or partially-invalid file: explicit review, atomic
        // choice, never silent truncation.
        setPendingImport({ incoming, invalid });
      }
    } catch (e) {
      setImportNote(`匯入失敗：${e instanceof Error ? e.message : String(e)}`);
    }
  };
  const resolveImport = (choice: "cancel" | "fit" | "replace") => {
    if (!pendingImport) return;
    const { incoming } = pendingImport;
    if (choice === "cancel") {
      setImportNote("已取消匯入，未有任何變更。");
    } else if (choice === "fit") {
      const { capacity } = importPlan(saved.length, incoming.length);
      setSaved([...saved, ...incoming.slice(0, capacity)]);
      setImportNote(
        `已匯入首 ${capacity} 個策略，其餘 ${incoming.length - capacity} 個未匯入（共 ${saved.length + capacity}/${LS_CAP}）。`);
    } else {
      const kept = incoming.slice(0, LS_CAP);
      setSaved(kept);
      setImportNote(
        `已取代全部已儲存策略，匯入 ${kept.length} 個${incoming.length > LS_CAP ? `，其餘 ${incoming.length - LS_CAP} 個未匯入` : ""}（共 ${kept.length}/${LS_CAP}）。`);
    }
    setPendingImport(null);
  };

  const sourceLabel = (source: string, sourceName?: string): string =>
    source === "manual" ? "手動設定"
      : sourceName
        ?? PRESETS.find((p) => p.id === source)?.name
        ?? saved.find((p) => p.id === source)?.name
        ?? "預設";

  const renderRecord = (record: ApplyRecord, inHistory: boolean) => {
    const suffix = inHistory ? `（最近變更：${record.presetName}）` : "";
    const resolved = recordResolved(record);
    return (
      <div>
        <p className="font-extrabold">
          已套用「{record.presetName}」· 新增 {record.added.length} 項
          {record.matched.length > 0 && ` · 已符合 ${record.matched.length} 項`}
          {record.conflicts.length > 0 && ` · 覆蓋 ${record.conflicts.length} 項`}
          {record.dropped.length > 0 && ` · 未套用 ${record.dropped.length} 項`}
        </p>
        {record.dropped.map((d) => (
          <p key={d.condId} className="mt-1 text-[12.5px] text-[var(--red)]">
            未套用 {COND_BY_ID.get(d.condId)?.label ?? d.condId}：{d.reason}
          </p>
        ))}
        {record.conflicts.map((c) => {
          const def = COND_BY_ID.get(c.condId);
          if (!def) return null;
          const done = c.outcome !== undefined;
          return (
            <div key={c.condId} className="mt-2 flex flex-wrap items-center gap-2 text-[13px]">
              <span className="min-w-0">
                <s className="text-[var(--dim)]">{def.fmt(c.oldValue)}</s>
                {" → "}<b>{def.fmt(c.newValue)}</b>
                <span className="text-[var(--dim)]">
                  （原來自{sourceLabel(c.oldSource, c.oldSourceName)}）
                </span>
              </span>
              <button type="button" disabled={done}
                aria-label={`還原條件 ${def.label}${suffix}`}
                onClick={() => revoke(record, c.condId)}
                className="ml-auto min-h-9 shrink-0 rounded-full border border-[var(--accent)] px-3 font-bold text-[var(--accent)] disabled:opacity-60">
                {done ? REVOKE_OUTCOME_ZH[c.outcome as RevokeOutcome] : "還原此項"}
              </button>
            </div>
          );
        })}
        {record.added.length > 0 && (
          <p className="mt-1.5 text-[12.5px] text-[var(--dim)]">
            新增：{record.added.map((id) => {
              const o = record.addedOutcomes[id];
              return `${COND_BY_ID.get(id)?.label ?? id}${o ? `（${REVOKE_OUTCOME_ZH[o]}）` : ""}`;
            }).join("、")}
          </p>
        )}
        {notes[record.operationId] && (
          <p className="mt-2 text-[12.5px] text-[var(--dim)]" aria-live="polite">
            {notes[record.operationId]}
          </p>
        )}
        <div className={inHistory ? "mt-3 flex gap-2" : "sticky bottom-0 -mx-1 mt-3 flex gap-2 bg-white px-1 pb-1 pt-2"}>
          <button type="button" disabled={resolved}
            aria-label={`撤銷整次套用 ${record.presetName}${suffix}`}
            onClick={() => revoke(record)}
            className="min-h-11 flex-1 rounded-full border border-[var(--border)] font-semibold disabled:opacity-50">
            {resolved ? "已處理" : "撤銷整次套用"}
          </button>
          {!inHistory && (
            <button type="button" aria-label="完成，關閉提示"
              onClick={() => setDismissedOp(record.operationId)}
              className="min-h-11 flex-1 rounded-full bg-[var(--accent)] font-extrabold text-white">
              完成
            </button>
          )}
        </div>
      </div>
    );
  };

  const presetCard = (preset: Preset, deletable: boolean) => {
    const state = presetState(conds, preset, absent);
    const { conds: normalized } = normalizeConds(preset.conds, absent);
    const hits = evalConds(rows, Object.fromEntries(
      Object.entries(normalized).map(([id, value]) => [id, { value, source: preset.id }]),
    )).length;
    const stateLabel = state === "applied" ? "已套用"
      : state === "matching" ? "已符合（非由此預設注入）"
      : state === "partial" ? "部分被覆蓋"
      : state === "modified" ? "已修改" : "";
    return (
      <article key={preset.id}
        className={`rounded-[var(--radius)] border bg-white p-3.5 ${
          state === "none" ? "border-[var(--border)]" : "border-[var(--accent)]"}`}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="font-extrabold">{preset.name}</h3>
            <p className="mt-0.5 text-[12.5px] leading-snug text-[var(--dim)]">{preset.desc}</p>
          </div>
          <span className="shrink-0 text-right">
            <b className="text-xl tabular-nums">{hits}</b>
            <span className="block text-[11px] text-[var(--faint)]">單獨命中</span>
          </span>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {Object.entries(normalized).map(([id, v]) => (
            <span key={id} className="rounded-full bg-[var(--surface-low)] px-2 py-0.5 text-[11px] font-semibold text-[var(--dim)]">
              {COND_BY_ID.get(id)?.fmt(v) ?? id}
            </span>
          ))}
        </div>
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <button type="button" aria-label={`套用預設 ${preset.name}`}
            onClick={() => apply(preset)}
            className="rounded-full bg-[var(--accent)] px-4 font-bold text-white">
            套用
          </button>
          <button type="button" aria-label={`以 ${preset.name} 微調`}
            onClick={() => { apply(preset); setMode("custom"); }}
            className="rounded-full border border-[var(--accent)] bg-white px-3.5 font-bold text-[var(--accent)]">
            以此微調
          </button>
          {stateLabel && (
            <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-extrabold text-[var(--accent)]">
              {stateLabel}
            </span>
          )}
          {deletable && (
            <button type="button" aria-label={`刪除已儲存策略 ${preset.name}`}
              onClick={() => setSaved(saved.filter((x) => x.id !== preset.id))}
              className="ml-auto min-h-9 rounded-full border border-[var(--border)] px-3 text-[12.5px] font-semibold text-[var(--dim)]">
              刪除
            </button>
          )}
        </div>
      </article>
    );
  };

  const importPlanNow = pendingImport
    ? importPlan(saved.length, pendingImport.incoming.length) : null;

  return (
    <section aria-label="預設與自訂篩選" className="space-y-3">
      <div className="flex rounded-full bg-[var(--surface-container)] p-1" role="group" aria-label="篩選模式">
        {([["preset", "預設篩選"], ["custom", "自訂篩選"]] as const).map(([key, label]) => (
          <button key={key} type="button" aria-label={`篩選模式：${label}`}
            aria-pressed={mode === key} onClick={() => setMode(key)}
            className={`min-h-9 flex-1 rounded-full text-[13.5px] font-extrabold ${
              mode === key ? "bg-[var(--accent)] text-white" : "text-[var(--dim)]"}`}>
            {label}{key === "custom" && Object.keys(conds).length > 0
              ? ` · ${Object.keys(conds).length}` : ""}
          </button>
        ))}
      </div>

      {/* Shared condition chips: the single source of truth in both modes */}
      <div className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[15px]">符合 <b className="text-xl tabular-nums">{resultCount}</b> 檔</span>
          <span className="text-[12.5px] text-[var(--dim)]">
            {Object.keys(conds).length === 0
              ? "未設條件（全池）"
              : `${Object.keys(conds).length} 項條件，全部符合（AND）`}
          </span>
          <span className="ml-auto flex gap-1.5">
            <button type="button" aria-label="儲存目前條件為策略"
              onClick={() => { setSaveOpen(true); setSaveError(""); }}
              className="rounded-full border border-[var(--border)] bg-white px-3 text-[12.5px] font-bold text-[var(--accent)]">
              儲存策略
            </button>
            {Object.keys(conds).length > 0 && (
              <button type="button" aria-label="清除全部條件"
                onClick={() => onConds({})}
                className="rounded-full border border-[var(--border)] bg-white px-3 text-[12.5px] font-bold text-[var(--dim)]">
                清除全部
              </button>
            )}
          </span>
        </div>
        {Object.keys(conds).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {sortedCondEntries(conds).map(([id, e]) => {
              const def = COND_BY_ID.get(id);
              if (!def) return null;
              return (
                <span key={id} className={chipCls}>
                  <button type="button" aria-label={`編輯條件 ${def.fmt(e.value)}`}
                    onClick={() => setEditing(id)}
                    className="flex min-h-9 min-w-0 items-center truncate text-left">
                    {def.fmt(e.value)}
                    {e.source !== "manual" && (
                      <span className="ml-1 font-semibold opacity-70">
                        · {sourceLabel(e.source, e.sourceName)}
                      </span>
                    )}
                  </button>
                  <button type="button" aria-label={`移除條件 ${def.label}`}
                    onClick={() => removeCond(id)}
                    className="relative min-h-7 min-w-7 shrink-0 rounded-full bg-white/70 font-extrabold after:absolute after:-inset-1 after:content-['']">
                    ✕
                  </button>
                </span>
              );
            })}
          </div>
        )}
        {mode === "preset" && (
          <p className="mt-2 text-[12.5px] leading-relaxed text-[var(--dim)]">
            預設係條件注入器：套用會將條件寫入自訂篩選（可改可刪），可疊加多個；
            已有條件保留，同一條件衝突以最新套用為準並彈出提示供撤銷。
          </p>
        )}
        {history.length > 0 && (
          <div className="mt-2.5 border-t border-[var(--border)] pt-2.5">
            <button type="button" aria-label={`最近變更，共 ${history.length} 次套用`}
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen(!historyOpen)}
              className="min-h-9 rounded-full border border-[var(--border)] bg-white px-3.5 text-[12.5px] font-bold text-[var(--accent)]">
              最近變更（{history.length}）{historyOpen ? " ▴" : " ▾"}
            </button>
            {historyOpen && (
              <div className="mt-2 space-y-2.5" aria-label="最近變更列表">
                {history.map((record) => (
                  <div key={record.operationId}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface-low)] p-3">
                    {renderRecord(record, true)}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {mode === "preset" ? (
        <div className="space-y-2.5">
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {PRESETS.map((p) => presetCard(p, false))}
          </div>
          <h3 className="pt-1 font-extrabold">
            我的策略 <span className="text-[12.5px] font-semibold text-[var(--dim)]">
              {saved.length}/{LS_CAP} · 存於此裝置</span>
          </h3>
          {saved.length === 0 ? (
            <p className="rounded-[var(--radius)] border border-[var(--border)] bg-white p-3.5 text-[13px] text-[var(--dim)]">
              未有已儲存策略。在上方條件列撳「儲存策略」，或匯入 JSON。
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {saved.map((x) => presetCard(
                { id: x.id, name: x.name, desc: "自訂儲存策略", conds: x.conds }, true))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" aria-label="匯出策略 JSON" onClick={exportJson}
              disabled={saved.length === 0}
              className="rounded-full border border-[var(--border)] bg-white px-3.5 font-semibold disabled:opacity-40">
              匯出 JSON
            </button>
            <button type="button" aria-label="匯入策略 JSON"
              onClick={() => fileRef.current?.click()}
              className="rounded-full border border-[var(--border)] bg-white px-3.5 font-semibold">
              匯入 JSON
            </button>
            <input ref={fileRef} type="file" accept="application/json,.json"
              aria-label="選擇策略 JSON 檔案" className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void importJson(f);
                e.target.value = "";
              }} />
          </div>
          {importNote && (
            <p role="status" className="text-sm text-[var(--dim)]">{importNote}</p>
          )}
        </div>
      ) : (
        <button type="button" aria-label="添加條件" onClick={() => setPickerOpen(true)}
          className="w-full rounded-[var(--radius)] border-2 border-dashed border-[var(--accent)] bg-white py-3.5 font-extrabold text-[var(--accent)]">
          ＋ 添加條件（{COND_DEFS.filter((d) => d.available).length} 項可選）
        </button>
      )}

      {pickerOpen && (
        <ConditionPicker conds={conds} absent={absent}
          onClose={() => setPickerOpen(false)}
          onPick={(id) => { setPickerOpen(false); setEditing(id); }} />
      )}
      {editing && COND_BY_ID.get(editing) && (
        <AttributeSheet def={COND_BY_ID.get(editing) as CondDef} rows={rows}
          conds={conds} absent={absent}
          onClose={() => setEditing(null)}
          onApply={(v) => { setManual(editing, v); setEditing(null); }}
          onRemove={conds[editing] ? () => { removeCond(editing); setEditing(null); } : undefined} />
      )}
      {saveOpen && (
        <Modal label="儲存策略" onClose={() => setSaveOpen(false)}>
          <div className="absolute inset-x-4 bottom-6 mx-auto max-w-md rounded-2xl bg-white p-4 pb-safe shadow-2xl sm:bottom-auto sm:top-1/3">
            <h3 className="font-extrabold">儲存策略</h3>
            <p className="mt-1 text-[12.5px] text-[var(--dim)]">
              儲存目前 {Object.keys(conds).length} 項條件，之後可如預設般套用／微調（上限 {LS_CAP} 個）。
            </p>
            <input aria-label="策略名稱" value={saveName} maxLength={40}
              placeholder="策略名稱" onChange={(e) => setSaveName(e.target.value)}
              className="mt-3 w-full rounded-lg border border-[var(--border)] px-3" />
            {saveError && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{saveError}</p>}
            <div className="mt-3 flex gap-2">
              <button type="button" aria-label="取消儲存策略" onClick={() => setSaveOpen(false)}
                className="flex-1 rounded-full border border-[var(--border)] font-semibold">取消</button>
              <button type="button" aria-label="確認儲存策略" onClick={saveStrategy}
                className="flex-[2] rounded-full bg-[var(--accent)] font-extrabold text-white">儲存</button>
            </div>
          </div>
        </Modal>
      )}
      {pendingImport && importPlanNow && (
        <Modal label="匯入策略審核" onClose={() => resolveImport("cancel")}>
          <div className="absolute inset-x-4 bottom-6 mx-auto max-h-[85dvh] max-w-md overflow-y-auto rounded-2xl bg-white p-4 pb-safe shadow-2xl sm:bottom-auto sm:top-1/4">
            <h3 className="font-extrabold">匯入審核</h3>
            <p className="mt-1 text-[13px] leading-relaxed text-[var(--dim)]">
              檔案有 {pendingImport.incoming.length} 個有效策略；現有 {saved.length}/{LS_CAP}，
              尚可容納 {importPlanNow.capacity} 個
              {importPlanNow.overflow > 0 && `，超出 ${importPlanNow.overflow} 個`}。
              未作選擇前不會匯入任何策略，亦不會靜默截斷。
            </p>
            <ul className="mt-2 max-h-36 space-y-1 overflow-y-auto text-[13px]">
              {pendingImport.incoming.map((x, i) => (
                <li key={x.id} className="flex justify-between gap-2">
                  <span className="truncate">{i + 1}. {x.name}</span>
                  <span className="shrink-0 text-[var(--faint)]">
                    {Object.keys(x.conds).length} 項條件
                  </span>
                </li>
              ))}
            </ul>
            {pendingImport.invalid.length > 0 && (
              <div className="mt-2 rounded-xl bg-[var(--surface-low)] p-2.5 text-[12.5px] text-[var(--dim)]">
                {pendingImport.invalid.map((x, i) => (
                  <p key={i}>{x.name}：{x.reason}</p>
                ))}
              </div>
            )}
            <div className="mt-3 space-y-2">
              {importPlanNow.capacity > 0 && (
                <button type="button"
                  aria-label={`只匯入首 ${Math.min(importPlanNow.capacity, pendingImport.incoming.length)} 個策略`}
                  onClick={() => resolveImport("fit")}
                  className="w-full rounded-full bg-[var(--accent)] py-2.5 font-extrabold text-white">
                  只匯入首 {Math.min(importPlanNow.capacity, pendingImport.incoming.length)} 個
                  {importPlanNow.overflow > 0 && `（其餘 ${importPlanNow.overflow} 個不匯入）`}
                </button>
              )}
              <button type="button" aria-label="取代全部已儲存策略並匯入"
                onClick={() => resolveImport("replace")}
                className="w-full rounded-full border border-[var(--accent)] py-2.5 font-bold text-[var(--accent)]">
                取代全部已儲存（{saved.length} 個）並匯入
                {pendingImport.incoming.length > LS_CAP &&
                  `首 ${LS_CAP} 個`}
              </button>
              <button type="button" aria-label="取消匯入"
                onClick={() => resolveImport("cancel")}
                className="w-full rounded-full border border-[var(--border)] py-2.5 font-semibold">
                取消（不匯入任何策略）
              </button>
            </div>
          </div>
        </Modal>
      )}
      {toast && (
        <div className="fixed inset-x-0 bottom-0 z-50 px-3 pb-safe" role="alert"
          aria-label={`已套用 ${toast.presetName}`}>
          <div className="mx-auto mb-16 max-h-[70dvh] max-w-xl overflow-y-auto overscroll-contain rounded-2xl border border-[var(--border)] bg-white p-4 shadow-2xl">
            {renderRecord(toast, false)}
          </div>
        </div>
      )}
    </section>
  );
}

function ConditionPicker({
  conds, absent, onClose, onPick,
}: {
  conds: CondState;
  absent: AbsentMap;
  onClose: () => void;
  onPick: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [cat, setCat] = useState(COND_CATS[0] ?? "");
  const q = query.trim().toLowerCase();
  const list = COND_DEFS.filter((d) =>
    q ? `${d.label} ${d.cat}`.toLowerCase().includes(q) : d.cat === cat);
  const dialogRef = useDialog<HTMLDivElement>(onClose);
  return (
    <div ref={dialogRef} tabIndex={-1}
      className="fixed inset-0 z-50 bg-[var(--bg)] outline-none"
      role="dialog" aria-modal="true" aria-label="選擇條件">
      <div className="mx-auto flex h-full max-w-2xl flex-col px-4 pb-safe pt-safe">
        <div className="flex items-center gap-2 py-3">
          <button type="button" aria-label="返回" onClick={onClose}
            className="min-h-9 min-w-9 rounded-full border border-[var(--border)] bg-white">←</button>
          <h2 className="text-lg font-extrabold">選擇條件</h2>
          <span className="ml-auto text-[12.5px] tabular-nums text-[var(--dim)]">
            已選 {Object.keys(conds).length} 項
          </span>
        </div>
        <input aria-label="搜尋條件" type="search" placeholder="搜尋條件"
          value={query} onChange={(e) => setQuery(e.target.value)}
          className="w-full rounded-full border border-[var(--border)] bg-white px-4" />
        {!q && (
          <div className="mt-2.5 flex gap-1.5 overflow-x-auto pb-1" role="group"
            aria-label="條件分類" style={{ scrollbarWidth: "none" }}>
            {COND_CATS.map((c) => (
              <button key={c} type="button" aria-label={`條件分類 ${c}`}
                aria-pressed={cat === c} onClick={() => setCat(c)}
                className={`min-h-9 shrink-0 whitespace-nowrap rounded-full px-3.5 text-[13px] font-bold ${
                  cat === c ? "bg-[var(--accent)] text-white"
                    : "border border-[var(--border)] bg-white text-[var(--dim)]"}`}>
                {c}
              </button>
            ))}
          </div>
        )}
        <ul className="mt-2 flex-1 divide-y divide-[var(--border)] overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-white">
          {list.length === 0 && (
            <li className="p-4 text-sm text-[var(--dim)]">無符合搜尋的條件。</li>
          )}
          {list.map((d) => (
            <li key={d.id}>
              <button type="button" disabled={!d.available}
                aria-label={d.available
                  ? `條件 ${d.label}${conds[d.id] ? "（已設定）" : ""}`
                  : `條件 ${d.label}，本次快照未匯出`}
                onClick={() => onPick(d.id)}
                className="flex w-full items-center gap-2 px-4 py-3 text-left disabled:opacity-50">
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold">{d.label}</span>
                  {(d.hint || !d.available ||
                    (effectiveAbsent(d, absent)?.length ?? 0) > 0) && (
                    <span className="block truncate text-[12px] text-[var(--faint)]">
                      {d.available
                        ? [d.hint,
                           (effectiveAbsent(d, absent)?.length ?? 0) > 0
                             ? `${effectiveAbsent(d, absent)?.length} 項本次未出現`
                             : ""].filter(Boolean).join(" · ")
                        : `本次快照未匯出 · ${d.hint ?? ""}`}
                    </span>
                  )}
                </span>
                {conds[d.id] && (
                  <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-extrabold text-[var(--accent)]">
                    已設定
                  </span>
                )}
                <span aria-hidden className="shrink-0 text-[var(--faint)]">›</span>
              </button>
            </li>
          ))}
        </ul>
        <button type="button" aria-label="完成選擇條件" onClick={onClose}
          className="my-3 w-full rounded-full bg-[var(--accent)] py-3 font-extrabold text-white">
          完成
        </button>
      </div>
    </div>
  );
}

function AttributeSheet({
  def, rows, conds, absent, onClose, onApply, onRemove,
}: {
  def: CondDef;
  rows: Stock[];
  conds: CondState;
  absent: AbsentMap;
  onClose: () => void;
  onApply: (v: CondValue) => void;
  onRemove?: () => void;
}) {
  const [value, setValue] = useState<CondValue>(
    normalizeValue(def, conds[def.id]?.value ?? def.def, absent).value ?? def.def);
  // Preview runs the same normalized value through the same evaluator as
  // the result list, so the two counts can never diverge.
  const preview = useMemo(
    () => previewCount(rows, conds, def.id, value, absent),
    [rows, conds, def.id, value, absent],
  );
  const numVal = typeof value === "number" ? value : 0;
  const rangeVal: [number, number] = Array.isArray(value) && typeof value[0] === "number"
    ? (value as [number, number]) : [def.min ?? 0, def.max ?? 0];
  const multiVal = Array.isArray(value) ? (value as string[]) : [];
  const dialogRef = useDialog<HTMLDivElement>(onClose);
  return (
    <div ref={dialogRef} tabIndex={-1}
      className="fixed inset-0 z-50 outline-none"
      role="dialog" aria-modal="true" aria-label={`設定條件 ${def.label}`}>
      <div className="absolute inset-0 bg-black/35" onClick={onClose} />
      <div className="absolute inset-x-0 bottom-0 mx-auto max-h-[88dvh] max-w-xl overflow-y-auto rounded-t-3xl bg-white p-4 pb-safe shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-lg font-extrabold">{def.label}</h3>
            {def.hint && <p className="text-[12.5px] text-[var(--dim)]">{def.hint}</p>}
          </div>
          <button type="button" aria-label="關閉屬性設定" onClick={onClose}
            className="min-h-9 min-w-9 rounded-full border border-[var(--border)]">✕</button>
        </div>

        {(def.kind === "min" || def.kind === "max") && (
          <div className="mt-4">
            <div className="flex items-center justify-between tabular-nums">
              <span className="text-sm font-semibold">{def.kind === "max" ? "上限" : "下限"}</span>
              <b className="text-xl">{numVal}{def.unit}</b>
            </div>
            <input aria-label={`${def.label} ${def.kind === "max" ? "上限" : "下限"}`}
              type="range" min={def.min} max={def.max} step={def.step} value={numVal}
              onChange={(e) => setValue(Number(e.target.value))}
              className="mt-2 w-full accent-[#781f00]" />
            <div className="flex justify-between text-[11.5px] tabular-nums text-[var(--faint)]">
              <span>{def.min}{def.unit}</span><span>{def.max}{def.unit}</span>
            </div>
          </div>
        )}
        {def.kind === "stepper" && (
          <div className="mt-4 flex items-center justify-center gap-4">
            <button type="button" aria-label={`減少 ${def.label}`}
              disabled={numVal <= (def.min ?? 0)}
              onClick={() => setValue(numVal - (def.step ?? 1))}
              className="min-h-11 min-w-11 rounded-full border border-[var(--border)] text-xl font-extrabold disabled:opacity-40">−</button>
            <b className="min-w-20 text-center text-2xl tabular-nums">≥ {numVal}{def.unit}</b>
            <button type="button" aria-label={`增加 ${def.label}`}
              disabled={numVal >= (def.max ?? 0)}
              onClick={() => setValue(numVal + (def.step ?? 1))}
              className="min-h-11 min-w-11 rounded-full border border-[var(--border)] text-xl font-extrabold disabled:opacity-40">＋</button>
          </div>
        )}
        {def.kind === "range" && (
          <div className="mt-4 space-y-3">
            {([0, 1] as const).map((i) => (
              <div key={i}>
                <div className="flex items-center justify-between tabular-nums">
                  <span className="text-sm font-semibold">{i === 0 ? "下限" : "上限"}</span>
                  <b>{rangeVal[i]}{def.unit}</b>
                </div>
                <input aria-label={`${def.label} ${i === 0 ? "下限" : "上限"}`}
                  type="range" min={def.min} max={def.max} step={def.step}
                  value={rangeVal[i]}
                  onChange={(e) => {
                    const n = Number(e.target.value);
                    const next: [number, number] = i === 0
                      ? [Math.min(n, rangeVal[1]), rangeVal[1]]
                      : [rangeVal[0], Math.max(n, rangeVal[0])];
                    setValue(next);
                  }}
                  className="mt-1 w-full accent-[#781f00]" />
              </div>
            ))}
          </div>
        )}
        {(def.kind === "multi" || def.kind === "tri") && (
          <div className="mt-4 flex flex-wrap gap-1.5" role="group" aria-label={`${def.label} 選項`}>
            {(def.options ?? []).map(([key, label]) => {
              const isAbsent = effectiveAbsent(def, absent)?.includes(key) ?? false;
              const disabledReason = def.disabledOptions?.[key];
              const active = def.kind === "tri" ? value === key : multiVal.includes(key);
              return (
                <button key={key} type="button" disabled={isAbsent || !!disabledReason}
                  aria-label={`${def.label}：${label}${isAbsent ? "，本次快照未出現" : disabledReason ? `，不可選：${disabledReason}` : ""}`}
                  aria-pressed={active}
                  onClick={() => {
                    if (def.kind === "tri") setValue(key);
                    else setValue(active
                      ? multiVal.filter((x) => x !== key)
                      : [...multiVal, key]);
                  }}
                  className={`min-h-9 rounded-full px-3.5 text-[13px] font-bold disabled:opacity-45 ${
                    active ? "bg-[var(--accent)] text-white"
                      : "border border-[var(--border)] bg-white text-[var(--dim)]"}`}>
                  {label}{isAbsent ? " · 未出現" : disabledReason ? " · 不可選" : ""}
                </button>
              );
            })}
            {def.disabledOptions && (
              <p className="w-full text-[12.5px] leading-relaxed text-[var(--dim)]">
                {Object.values(def.disabledOptions).join("；")}
              </p>
            )}
            {(effectiveAbsent(def, absent)?.length ?? 0) > 0 && (
              <p className="w-full text-[12.5px] text-[var(--dim)]">
                「未出現」= 偵測器有此選項，但本次快照無任何股票命中；與欄位「未匯出」不同。
              </p>
            )}
          </div>
        )}

        <p className="mt-4 text-center text-sm tabular-nums" aria-live="polite">
          套用後符合 <b className="text-lg text-[var(--accent)]">{preview}</b> 檔
          <span className="text-[var(--dim)]">（連同其他已設條件）</span>
        </p>
        <div className="mt-3 flex gap-2">
          {onRemove && (
            <button type="button" aria-label={`移除條件 ${def.label}`} onClick={onRemove}
              className="rounded-full border border-[var(--border)] px-4 font-semibold text-[var(--red)]">
              移除
            </button>
          )}
          <button type="button" aria-label="重置屬性"
            onClick={() => setValue(def.def)}
            className="flex-1 rounded-full border border-[var(--border)] font-semibold">
            重置
          </button>
          <button type="button" aria-label={`套用條件 ${def.label}`}
            disabled={(def.kind === "multi" && multiVal.length === 0) ||
              normalizeValue(def, value, absent).value === null}
            onClick={() => {
              const normalized = normalizeValue(def, value, absent).value;
              if (normalized !== null) onApply(normalized);
            }}
            className="flex-[2] rounded-full bg-[var(--accent)] font-extrabold text-white disabled:opacity-40">
            完成
          </button>
        </div>
        {def.kind === "multi" && multiVal.length === 0 && (
          <p className="mt-2 text-center text-[12.5px] text-[var(--dim)]">
            請至少選一項，或撳「移除」取消此條件。
          </p>
        )}
      </div>
    </div>
  );
}
