import { integer, sqliteTable, text } from "drizzle-orm/sqlite-core";

// User-starred symbols. The scan snapshot itself is embedded real data
// (scan-data.json, asOf 2026-12-21); user state is the watchlist plus the
// per-symbol Finviz manual-compare status.
export const watchlist = sqliteTable("watchlist", {
  symbol: text("symbol").primaryKey(),
  createdAt: integer("created_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Last manual live refresh (single row, id=1): CNN Fear & Greed payload,
// index quotes and the Yahoo whole-market mover lists (day gainers/losers/
// most actives) as JSON, each nullable so a partial refresh keeps the old
// part. Screener data stays the embedded snapshot; only sentiment, indices
// and those three mover lists refresh, and only when the user taps the
// header button (no auto-refresh).
export const liveSnapshot = sqliteTable("live_snapshot", {
  id: integer("id").primaryKey(),
  cnnJson: text("cnn_json"),
  indicesJson: text("indices_json"),
  moversJson: text("movers_json"),
  volatilityJson: text("volatility_json"),
  refreshedAt: integer("refreshed_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Per-symbol SEC EDGAR fundamentals + Form 4 insider-proxy payload,
// fetched lazily when a stock detail opens (direct EDGAR JSON/XML
// endpoints via the EdgarTools thin layer) and cached here so
// reopening a detail does not refetch. Refreshed on demand from the
// detail panel, or automatically once older than 7 days (filing cadence). This is NOT
// institutional holdings and never feeds CAN SLIM I; official I is the
// enforced I v1 SEC 13F outcome (sec13f.ts, operator decision
// 2026-12-22, promotion gate unmet), Yahoo holders fallback only.
export const fundamentalsCache = sqliteTable("fundamentals_cache", {
  symbol: text("symbol").primaryKey(),
  cik: integer("cik"),
  payloadJson: text("payload_json").notNull(),
  fetchedAt: integer("fetched_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Per-symbol Yahoo holders payload (institutionOwnership top holders
// with quarterly reportDate + majorHoldersBreakdown), fetched lazily
// when a stock detail opens and cached here (7d soft TTL, manual refresh
// in the detail panel). Unofficial Yahoo endpoint, same status as the
// panel's other Yahoo fields; holders are quarterly/lagged, never
// real-time, and the report date is stored in the payload. Fetch
// failure with no cache falls back to unknown in the UI.
export const holdersCache = sqliteTable("holders_cache", {
  symbol: text("symbol").primaryKey(),
  payloadJson: text("payload_json").notNull(),
  fetchedAt: integer("fetched_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Manual Finviz cross-check per symbol: "match" （一致） or "mismatch"
// （不一致）; no row means 未比對.
export const finvizCompare = sqliteTable("finviz_compare", {
  symbol: text("symbol").primaryKey(),
  status: text("status", { enum: ["match", "mismatch"] }).notNull(),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Durable provider gate (Phase 0-1 Yahoo containment): after an HTTP
// 429 from Yahoo holders, cooldown_until blocks further Yahoo calls
// (10min doubling per strike, 6h cap); cached last-good is served.
export const providerGate = sqliteTable("provider_gate", {
  provider: text("provider").primaryKey(),
  cooldownUntil: integer("cooldown_until", { mode: "timestamp_ms" }).notNull(),
  strikes: integer("strikes").notNull().default(0),
});
