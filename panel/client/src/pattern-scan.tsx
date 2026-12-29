import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type ApiResponse } from "./api";
import { InfoButton } from "./dialog";
// Counts come from the single pattern projection (pattern-projection.ts):
// the server query supplies the 65-detector catalog identity and the
// drilldown level detail (entry/stop/target), never the counts.
import {
  PATTERN_SCAN_V4, PS_STATUS_ZH, PS_TIMEFRAME_ZH, formatCount,
  projectPatternGrid, reconcileVcp, summarizePatterns,
  type ProjectedSignal, type PsStatus,
} from "./pattern-projection";

// Pattern Scan grid + per-stock RR (2026-12-28). Layout borrows the
// reference image's tile grid / timeframe / status / similarity
// filters, restyled to the panel's cream/rust/teal. Descriptive
// geometry only: quality = geometric fit (not probability), RR =
// level arithmetic (not advice). 1H/4H unavailable_no_source.

type Scan = ApiResponse<typeof api, "getScan">;
type Stock = Scan["results"][number];
type PatternEntry = NonNullable<Stock["patternScan"]["bestActive"]>;

export const TF_ZH: Record<string, string> = PS_TIMEFRAME_ZH;
export const STATUS5_ZH: Record<string, string> = {
  all: "全部",
  ...PS_STATUS_ZH,
};
export const RR_REASON_ZH: Record<string, string> = {
  missing_target: "無量度目標",
  missing_stop: "無止蝕／失效價",
  missing_entry: "無入場／觸發價",
  direction_undetermined: "方向未定（中性形態形成中）",
  status_extended: "已延伸（離觸發價逾 5%）",
  status_expired: "已失效／過期",
  unreasonable_levels: "水平不合理（風險太細／太大或 RR > 10）",
  nonpositive_risk: "風險非正數（止蝕喺入場價錯誤一邊）",
  nonpositive_reward: "回報非正數（目標喺入場價錯誤一邊）",
  no_active_pattern_with_known_rr: "無 active 形態帶已知 RR",
  not_in_pattern_scan: "不在形態掃描池",
};

export function fmtRR(v: number | null | undefined): string {
  return v === null || v === undefined ? "未知" : v.toFixed(2);
}
function fmt(n: number | null | undefined): string {
  return n === null || n === undefined ? "—" : n.toFixed(2);
}

/** One-line RR summary for screener / watchlist rows. */
export function rrSummaryText(s: Stock): string {
  const b = s.patternScan.bestActive;
  if (!b) {
    return `RR 未知（${RR_REASON_ZH[s.patternScan.unknownReason ?? ""] ?? "無已知 RR"}）`;
  }
  return `RR ${fmtRR(b.rr)} · ${b.nameZh}（${TF_ZH[b.timeframe] ?? b.timeframe}·${STATUS5_ZH[b.status5] ?? b.status5}）`;
}

// Simple line glyphs (schematic, not price data), coloured by direction.
const GLYPH: Record<string, string> = {
  SYMMETRIC_TRIANGLE_BULLISH: "4,26 14,14 22,20 30,15 38,19 58,6",
  SYMMETRIC_TRIANGLE_BEARISH: "4,10 14,22 22,16 30,21 38,17 58,30",
  SYMMETRIC_TRIANGLE: "4,8 20,14 34,17 48,18 60,18 48,20 34,23 20,27 4,30",
  DOUBLE_BOTTOM: "6,8 18,28 30,14 42,28 58,8",
  DOUBLE_TOP: "6,28 18,8 30,22 42,8 58,28",
  TRIPLE_BOTTOM: "4,8 13,27 22,13 31,27 40,13 49,27 60,8",
  TRIPLE_TOP: "4,28 13,9 22,23 31,9 40,23 49,9 60,28",
  MULTIPLE_BOTTOM: "2,10 9,26 16,14 23,26 30,14 37,26 44,14 51,26 62,8",
  MULTIPLE_TOP: "2,26 9,10 16,22 23,10 30,22 37,10 44,22 51,10 62,28",
  BULL_FLAG: "4,30 20,8 28,14 36,11 44,16 60,6",
  BEAR_FLAG: "4,6 20,28 28,22 36,25 44,20 60,30",
  HIGH_TIGHT_FLAG: "4,31 16,7 24,11 32,9 40,12 60,5",
  FALLING_WEDGE: "4,6 16,20 26,15 36,24 46,20 60,10",
  RISING_WEDGE: "4,30 16,16 26,21 36,12 46,16 60,26",
  INVERSE_HEAD_SHOULDERS: "4,10 14,24 22,15 32,30 42,15 50,24 60,8",
  HEAD_SHOULDERS: "4,26 14,12 22,21 32,6 42,21 50,12 60,28",
  CUP_HANDLE: "4,8 10,24 20,30 32,30 42,24 48,10 54,16 60,7",
  INVERSE_CUP_HANDLE: "4,28 10,12 20,6 32,6 42,12 48,26 54,20 60,29",
  ROUNDING_BOTTOM: "4,8 12,22 22,29 32,31 42,29 52,22 60,8",
  ROUNDING_TOP: "4,28 12,14 22,7 32,5 42,7 52,14 60,28",
  ASCENDING_TRIANGLE: "4,28 16,12 26,22 38,12 48,20 60,12",
  DESCENDING_TRIANGLE: "4,8 16,24 26,14 38,24 48,16 60,24",
  RECTANGLE: "4,12 16,24 28,12 40,24 52,12 60,20",
  CHANNEL_UP: "4,28 18,16 30,21 44,10 60,5",
  CHANNEL_DOWN: "4,8 18,20 30,15 44,26 60,31",
  CHANNEL: "4,18 16,10 28,24 40,12 52,24 60,16",
  BROADENING_BOTTOM: "20,12 30,20 40,12 14,26 46,26 6,32",
  BROADENING_TOP: "20,24 30,16 40,24 14,10 46,10 6,4",
  PIPE_BOTTOM: "6,8 18,10 24,30 30,30 34,12 58,9",
  PIPE_TOP: "6,28 18,26 24,6 30,6 34,24 58,27",
  ISLAND_REVERSAL_BOTTOM: "4,10 16,26 26,28 34,28 40,20 48,20 60,8",
  ISLAND_REVERSAL_TOP: "4,26 16,10 26,8 34,8 40,16 48,16 60,28",
  VCP: "4,28 14,10 22,22 30,13 38,19 46,15 60,6",
  HORIZONTAL_SUPPORT: "4,12 16,26 28,14 40,26 52,15 60,10",
  HORIZONTAL_RESISTANCE: "4,24 16,10 28,22 40,10 52,21 60,26",
  TL_SUPPORT: "4,30 16,18 28,22 40,12 60,6",
  TL_RESISTANCE: "4,6 16,18 28,14 40,24 60,30",
  BULL_PENNANT: "4,30 20,8 30,14 38,12 46,16 60,6",
  BEAR_PENNANT: "4,6 20,28 30,22 38,24 46,20 60,30",
  DIAMOND_TOP: "20,18 32,6 44,18 32,30 20,18 60,28",
  DIAMOND_BOTTOM: "20,18 32,30 44,18 32,6 20,18 60,8",
  HORN_TOP: "4,24 16,6 24,22 38,6 48,24 60,28",
  HORN_BOTTOM: "4,12 16,30 24,14 38,30 48,12 60,8",
  ASCENDING_SCALLOP: "4,10 14,26 28,30 42,24 54,12 60,8",
  DESCENDING_SCALLOP: "4,26 14,10 28,6 42,12 54,24 60,28",
  WOLFE_WAVE_BULLISH: "4,26 16,10 28,28 40,14 50,31 60,12",
  WOLFE_WAVE_BEARISH: "4,10 16,26 28,8 40,22 50,5 60,24",
  BARR_TOP: "4,26 20,20 34,16 46,5 54,18 60,24",
  BARR_BOTTOM: "4,10 20,16 34,20 46,31 54,18 60,12",
  BROADENING_RIGHT_ANGLED_ASCENDING: "4,22 24,22 44,22 12,14 52,6",
  BROADENING_RIGHT_ANGLED_DESCENDING: "4,14 24,14 44,14 12,22 52,30",
  BROADENING_WEDGE_ASCENDING: "4,24 24,16 44,8 12,28 52,20",
  BROADENING_WEDGE_DESCENDING: "4,12 24,20 44,28 12,8 52,16",
  COMPLEX_HEAD_SHOULDERS: "2,26 10,14 17,22 26,14 33,5 41,14 48,22 55,14 62,28",
  COMPLEX_INVERSE_HEAD_SHOULDERS: "2,10 10,22 17,14 26,22 33,31 41,22 48,14 55,22 62,8",
  ABCD_BULLISH: "4,8 18,26 32,14 46,28 60,12",
  ABCD_BEARISH: "4,28 18,10 32,22 46,8 60,24",
  GARTLEY_BULLISH: "4,8 16,28 28,16 38,22 48,29 60,12",
  GARTLEY_BEARISH: "4,28 16,8 28,20 38,14 48,7 60,24",
  BAT_BULLISH: "4,8 16,26 28,15 38,21 48,30 60,12",
  BAT_BEARISH: "4,28 16,10 28,21 38,15 48,6 60,24",
  BUTTERFLY_BULLISH: "4,10 16,28 28,16 38,23 50,32 60,14",
  BUTTERFLY_BEARISH: "4,26 16,8 28,20 38,13 50,4 60,22",
  CRAB_BULLISH: "4,12 16,26 28,17 38,22 50,33 60,14",
  CRAB_BEARISH: "4,24 16,10 28,19 38,14 50,3 60,22",
};

function Glyph({ pattern, direction }: { pattern: string; direction: string }) {
  const color =
    direction === "bullish"
      ? "var(--green)"
      : direction === "bearish"
        ? "var(--red)"
        : "var(--dim)";
  return (
    <svg viewBox="0 0 64 36" className="h-9 w-16" aria-hidden focusable="false">
      <polyline
        points={GLYPH[pattern] ?? "4,26 20,12 36,20 60,8"}
        fill="none"
        stroke={color}
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

type Tf = "daily" | "weekly" | "monthly" | "1H" | "4H";
type Status = "all" | PsStatus;

function PillRow<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: [T, string][];
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={label}>
      <span className="w-12 shrink-0 text-[12.5px] font-bold text-[var(--dim)]">{label}</span>
      {options.map(([k, text]) => (
        <button
          key={k}
          type="button"
          aria-label={`${label} ${text}`}
          aria-pressed={value === k}
          onClick={() => onChange(k)}
          className={`min-h-9 rounded-full px-3 text-[13px] font-bold ${
            value === k
              ? "bg-[var(--accent)] text-white"
              : "border border-[var(--border)] bg-white text-[var(--dim)]"
          }`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

export function PatternScanCard({
  rows,
  signals,
  onSelect,
}: {
  rows: Stock[];
  /** The one projected signal list (App computes it once). */
  signals: ProjectedSignal[];
  onSelect: (s: Stock) => void;
}) {
  const [tf, setTf] = useState<Tf>("daily");
  const [status, setStatus] = useState<Status>("all");
  const [minQuality, setMinQuality] = useState(60);
  const [pattern, setPattern] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["pattern-scan", tf, status, minQuality, pattern],
    queryFn: () =>
      api.getPatternScan({ timeframe: tf, status, minQuality, pattern }),
  });
  const bySymbol = useMemo(() => new Map(rows.map((r) => [r.symbol, r])), [rows]);
  const d = q.data;
  // Grid/tile/drilldown counts from the projection; d.counts is only
  // the catalog (pattern/nameZh/direction, incl. zero-hit tiles).
  const grid = useMemo(
    () =>
      d
        ? projectPatternGrid(signals, d.counts, {
            timeframe: tf, status, minQuality, pattern,
          })
        : null,
    [d, signals, tf, status, minQuality, pattern],
  );
  const summary = useMemo(() => summarizePatterns(signals), [signals]);
  const selected = grid?.tiles.find((c) => c.pattern === pattern);
  return (
    <section
      id="pattern-scan"
      className="scroll-mt-24 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4"
      aria-label="形態掃描 Pattern Scan"
    >
      <h2 className="flex flex-wrap items-center gap-2 font-bold">
        形態掃描
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          {PATTERN_SCAN_V4.shadowLabel}
        </span>
        <span className="ml-auto text-[12px] font-semibold tabular-nums text-[var(--dim)]">
          掃描 {d?.universeCount ?? 518} 檔 · {TF_ZH[tf]} · asOf {d?.asOf ?? "2026-12-21"}
        </span>
        <InfoButton title="形態掃描說明">
          <p>
            形態引擎 muse.pattern_engine.v1（圖表形態 v4，65 個形態），日線／週線／月線由日線聚合，未完成嘅最後一期唔入偵測（週線去到上個完整週、月線去到上個月）。
            1H／4H 未有即市數據來源，標 unavailable，唔抓取、唔造數。
          </p>
          <p>
            相似度 = 幾何契合分 0–100（對稱／殘差 50%、結構高度／觸碰 30%、新近度 20%），唔係勝率、唔係預期回報。
            狀態：形成中（未穿觸發價）、剛突破（穿觸發價 3 棒內）、已確認、已延伸（離觸發價逾 5%）、已失效／過期。
          </p>
          <p>
            RR = 描述性水平運算：形成中入場 = 觸發價，剛突破／已確認入場 = 最後收市；止蝕 = 失效價，目標 = 量度投射。
            對稱形態形成中 RR = 1.00 係幾何構造，唔係訊號。計唔到就顯示未知同原因。偵測器重疊，磚面計數係訊號數（個訊號），
            唔係互斥分類，亦唔係檔數；杯柄／島形反轉本快照 0 訊號，照列出嚟唔隱藏。
          </p>
          <p>
            {PATTERN_SCAN_V4.shadowNote}
            {PATTERN_SCAN_V4.quarantineNote}
          </p>
        </InfoButton>
      </h2>

      <div className="mt-3 space-y-2">
        <PillRow
          label="週期"
          value={tf}
          onChange={(v) => setTf(v)}
          options={[
            ["daily", "日線"],
            ["weekly", "週線"],
            ["monthly", "月線"],
            ["1H", "1H 未有來源"],
            ["4H", "4H 未有來源"],
          ]}
        />
        <PillRow
          label="狀態"
          value={status}
          onChange={(v) => setStatus(v)}
          options={[
            ["all", "全部"],
            ["forming", "形成中"],
            ["just_breakout", "剛突破"],
            ["confirmed", "已確認"],
            ["extended", "已延伸"],
            ["expired", "已失效／過期"],
          ]}
        />
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="相似度（幾何契合）">
          <span className="w-12 shrink-0 text-[12.5px] font-bold text-[var(--dim)]">相似度</span>
          {[50, 60, 70, 80].map((v) => (
            <button
              key={v}
              type="button"
              aria-label={`相似度大於或等於 ${v}`}
              aria-pressed={minQuality === v}
              onClick={() => setMinQuality(v)}
              className={`min-h-9 rounded-full px-3 text-[13px] font-bold tabular-nums ${
                minQuality === v
                  ? "bg-[var(--accent)] text-white"
                  : "border border-[var(--border)] bg-white text-[var(--dim)]"
              }`}
            >
              ≥ {v}
            </button>
          ))}
          <span className="text-[11.5px] text-[var(--faint)]">幾何契合，唔係勝率</span>
        </div>
      </div>

      {q.isPending ? (
        <p className="py-8 text-center text-sm text-[var(--dim)]">載入形態掃描中…</p>
      ) : q.error || !d ? (
        <p className="py-8 text-center text-sm text-[var(--red)]">
          形態掃描載入失敗。
          <button type="button" onClick={() => q.refetch()} className="ml-2 rounded-full bg-[var(--accent)] px-3 font-bold text-white">
            重新載入
          </button>
        </p>
      ) : (
        <>
          {d.unavailable && (
            <p className="mt-3 rounded-xl bg-[var(--surface-low)] px-3 py-2.5 text-[13px] text-[var(--dim)]" role="status">
              {tf} 未有即市數據來源（unavailable_no_source）：唔抓取、唔造數。揀日線／週線／月線睇已掃描形態。
            </p>
          )}
          <p className="mt-3 text-[12.5px] tabular-nums text-[var(--dim)]">
            {PATTERN_SCAN_V4.version} shadow · {TF_ZH[tf]} · {STATUS5_ZH[status]} ·
            相似度 ≥ {minQuality}（顯示門檻；合約計數為 ≥0）：共{" "}
            {grid ? formatCount(grid.totalSignals) : "—"}（
            {grid ? formatCount(grid.totalStocks) : "—"}／掃描 {rows.length} 檔；全池{" "}
            {summary.v4StocksWithBestActive.count}/{rows.length}{" "}
            檔有 best active 形態帶已知 RR
            {grid && grid.quarantined.count > 0
              ? `；${formatCount(grid.quarantined)} quarantine 已失效／隔離，唔計入活躍`
              : ""}
            ）
          </p>
          <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
            {(grid?.tiles ?? []).map((c) => (
              <button
                key={c.pattern}
                type="button"
                aria-label={`${c.nameZh} ${formatCount(c.signals)}（${formatCount(c.stocks)}），撳睇股票清單`}
                aria-pressed={pattern === c.pattern}
                onClick={() => setPattern(pattern === c.pattern ? null : c.pattern)}
                className={`relative flex min-h-[104px] flex-col items-center justify-center gap-1 rounded-2xl border px-2 py-2.5 ${
                  pattern === c.pattern
                    ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                    : "border-[var(--border)] bg-[var(--surface-low)]"
                } ${c.signals.count === 0 ? "opacity-55" : ""}`}
              >
                <span className="absolute right-2.5 top-2 text-[13px] font-extrabold tabular-nums text-[var(--accent)]">
                  {c.signals.count}
                  <span className="ml-0.5 text-[10px] font-bold">訊號</span>
                </span>
                <Glyph pattern={c.pattern} direction={c.direction} />
                <span className="text-center text-[13px] font-bold leading-tight">{c.nameZh}</span>
              </button>
            ))}
          </div>

          {pattern && selected && (
            <div className="mt-3 rounded-2xl border border-[var(--border)] bg-[var(--surface-low)] p-3">
              <h3 className="flex flex-wrap items-center gap-2 text-[14px] font-extrabold">
                {selected.nameZh} · {TF_ZH[tf]} · {STATUS5_ZH[status]} · 相似度 ≥ {minQuality}
                <span className="tabular-nums text-[var(--dim)]">
                  {grid?.drilldown
                    ? `${formatCount(grid.drilldown.signals)} · ${formatCount(grid.drilldown.stocks)}`
                    : ""}
                </span>
                <button
                  type="button"
                  aria-label="清除形態篩選"
                  onClick={() => setPattern(null)}
                  className="ml-auto min-h-8 rounded-full border border-[var(--border)] bg-white px-3 text-[12px] font-bold text-[var(--dim)]"
                >
                  清除
                </button>
              </h3>
              {pattern === "VCP" && tf === "daily" && (() => { const v = reconcileVcp(signals); return (
                <p className="mt-2 text-[12px] leading-relaxed tabular-nums text-[var(--dim)]">
                  VCP 對數：上方總覽活躍 {formatCount(v.active)}（候選 {v.candidate.count} + 弱量 {v.weak.count} + 確認 {v.confirmed.count}，趨勢門檻已過）；
                  呢度 grid 係 v4 shadow 日線訊號，合約 ≥0 共 {formatCount(v.gridDailyContract)}、現篩選顯示如上，
                  含趨勢門檻未過 {formatCount(v.gridTrendGateFail)}（相似・非升勢，唔入活躍數）。
                </p> ); })()}
              {d.stocks.length === 0 ? (
                <p className="mt-2 text-sm text-[var(--dim)]">
                  呢個篩選下無股票（0 訊號照實顯示，唔隱藏形態）。
                </p>
              ) : (
                <ul className="mt-2 divide-y divide-[var(--border)]">
                  {d.stocks.slice(0, 50).map((p) => {
                    const stock = bySymbol.get(p.symbol);
                    return (
                      <li key={`${p.symbol}-${p.pattern}-${p.status5}`}>
                        <button
                          type="button"
                          aria-label={`查看 ${p.symbol} 詳情，${p.nameZh}，RR ${fmtRR(p.rr)}`}
                          disabled={!stock}
                          onClick={() => stock && onSelect(stock)}
                          className="flex w-full flex-wrap items-center gap-x-2.5 gap-y-0.5 py-2 text-left text-[13px] tabular-nums disabled:opacity-60"
                        >
                          <b className="text-[14px]">{p.symbol}</b>
                          <span className="max-w-[130px] truncate text-[var(--dim)]">{stock?.name ?? ""}</span>
                          <span className="rounded-full bg-white px-1.5 py-0.5 text-[11px] font-bold text-[var(--dim)]">
                            {STATUS5_ZH[p.status5] ?? p.status5}
                            {p.status5 === "expired"
                              ? ` · ${PATTERN_SCAN_V4.quarantineLabel}`
                              : ""}
                            {p.trendGate === "similar_not_uptrend"
                              ? " · 趨勢門檻未過（相似・非升勢）"
                              : ""}
                          </span>
                          <span className="text-[var(--dim)]">相似度 {p.quality}</span>
                          <span className="font-extrabold text-[var(--accent)]">RR {fmtRR(p.rr)}</span>
                          <span className="text-[var(--dim)]">
                            入場 {fmt(p.entry)} · 止蝕 {fmt(p.stop)} · 目標 {fmt(p.target)}
                            {p.rr === null && p.rrReason
                              ? `（未知：${RR_REASON_ZH[p.rrReason] ?? p.rrReason}）`
                              : ""}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
              {d.stocks.length > 50 && (
                <p className="mt-1.5 text-[12px] text-[var(--faint)]">
                  顯示相似度最高首 50 個訊號（共{" "}
                  {grid?.drilldown ? formatCount(grid.drilldown.signals) : ""}），
                  收窄狀態／相似度睇其餘。
                </p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function PatternRow({ p, badge }: { p: PatternEntry; badge?: string }) {
  return (
    <li className="rounded-xl bg-[var(--bg)] px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        {badge && (
          <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-[11px] font-bold text-white">
            {badge}
          </span>
        )}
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
          {p.direction === "bullish" ? "看漲" : p.direction === "bearish" ? "看跌" : "中性"}
        </span>
        <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-bold text-[var(--accent)]">
          {STATUS5_ZH[p.status5] ?? p.status5}
          {p.status5 === "expired" ? ` · ${PATTERN_SCAN_V4.quarantineLabel}` : ""}
          {p.trendGate === "similar_not_uptrend" ? " · 趨勢門檻未過" : ""}
        </span>
        <span className="tabular-nums text-[var(--dim)]">相似度 {p.quality}</span>
        <span className="ml-auto text-[15px] font-extrabold tabular-nums text-[var(--accent)]">
          RR {fmtRR(p.rr)}
        </span>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-sm tabular-nums sm:grid-cols-4">
        <div><dt className="text-[12px] text-[var(--faint)]">入場／觸發</dt><dd className="font-bold">{fmt(p.entry ?? p.trigger)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">止蝕／失效</dt><dd className="font-bold">{fmt(p.stop)}</dd></div>
        <div><dt className="text-[12px] text-[var(--faint)]">量度目標</dt><dd className="font-bold">{fmt(p.target)}</dd></div>
        <div>
          <dt className="text-[12px] text-[var(--faint)]">風險／回報</dt>
          <dd className="font-bold">
            {p.riskPct === null || p.rewardPct === null
              ? "—"
              : `${p.riskPct.toFixed(2)}% / ${p.rewardPct.toFixed(2)}%`}
          </dd>
        </div>
      </dl>
      {p.rr === null && (
        <p className="mt-1 text-[12.5px] text-[var(--dim)]">
          RR 未知：{RR_REASON_ZH[p.rrReason ?? ""] ?? p.rrReason ?? "水平不足"}（未知 ≠ 0）
        </p>
      )}
    </li>
  );
}

export function PatternRrSection({ stock: s }: { stock: Stock }) {
  const [tf, setTf] = useState<"daily" | "weekly" | "monthly">("daily");
  const q = useQuery({
    queryKey: ["stock-patterns", s.symbol],
    queryFn: () => api.getStockPatterns({ symbol: s.symbol }),
  });
  const best = s.patternScan.bestActive;
  const bestRr = s.patternScan.bestRr;
  const list = q.data?.timeframes[tf] ?? [];
  return (
    <section className="mt-4 rounded-[var(--radius)] border border-[var(--border)] bg-white p-4" aria-label="形態掃描與 RR">
      <h3 className="flex flex-wrap items-center gap-2 font-extrabold">
        形態掃描 · RR
        <span className="rounded-full bg-[var(--grey-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--dim)]">
          {PATTERN_SCAN_V4.shadowLabel}
        </span>
        <InfoButton title="RR 說明">
          <p>
            RR（風險回報比）= 量度目標距離 ÷ 止蝕距離。形成中入場 = 觸發價，剛突破／已確認入場 = 最後收市，止蝕 = 失效價。
            對稱形態（雙底／雙頂／頭肩）形成中 RR = 1.00 係幾何構造，唔係訊號。
          </p>
          <p>
            Best active = active 形態（形成中／剛突破／已確認）入面帶已知 RR、按狀態→相似度→RR 排第一嗰個；
            Best RR = RR 最高嗰個，兩者分開列，唔用窄止蝕 cherry-pick。相似度係幾何契合，唔係勝率。
            計唔到 RR 就顯示未知同原因。1H／4H 未有即市來源。
          </p>
        </InfoButton>
      </h3>
      {best ? (
        <ul className="mt-2 space-y-2">
          <PatternRow p={best} badge={`Best active · ${TF_ZH[best.timeframe] ?? best.timeframe}`} />
          {bestRr &&
            (bestRr.pattern !== best.pattern || bestRr.timeframe !== best.timeframe) && (
              <PatternRow p={bestRr} badge={`Best RR · ${TF_ZH[bestRr.timeframe] ?? bestRr.timeframe}`} />
            )}
        </ul>
      ) : (
        <p className="mt-2 rounded-xl bg-[var(--bg)] px-3 py-2.5 text-sm text-[var(--dim)]">
          RR 未知：{RR_REASON_ZH[s.patternScan.unknownReason ?? ""] ?? "無 active 形態帶已知 RR"}
          （未知 ≠ 0，唔代表無形態，見下方逐週期清單）
        </p>
      )}
      <div className="mt-3">
        <PillRow
          label="週期"
          value={tf}
          onChange={(v) => setTf(v)}
          options={[
            ["daily", "日線"],
            ["weekly", "週線"],
            ["monthly", "月線"],
          ]}
        />
        <p className="mt-1.5 text-[12px] text-[var(--faint)]">1H／4H 未有即市數據來源（unavailable）</p>
      </div>
      {q.isPending ? (
        <p className="py-6 text-center text-sm text-[var(--dim)]">載入形態清單中…</p>
      ) : q.error ? (
        <p className="py-6 text-center text-sm text-[var(--red)]">形態清單載入失敗，請重開詳情再試。</p>
      ) : list.length === 0 ? (
        <p className="mt-2 text-sm text-[var(--dim)]">{TF_ZH[tf]}無形態訊號。</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {[...list]
            .sort((a, b) => b.quality - a.quality)
            .map((p, i) => (
              <PatternRow key={`${p.pattern}-${p.status5}-${i}`} p={p} />
            ))}
        </ul>
      )}
    </section>
  );
}
