// Yahoo Finance holders (institutionOwnership + majorHoldersBreakdown)
// via the unofficial quoteSummary endpoint. Same unofficial-source
// status as the panel's other Yahoo fields (index quotes, whole-market
// movers): the user accepted Yahoo here with the understanding that
// sources will be swapped later and Yahoo becomes the fallback.
//
// Holders data is NOT real-time: each institution row carries a
// reportDate (quarterly 13F-style reporting, lagged). The breakdown
// block has no date of its own. Both the report date and our fetch
// time are surfaced so the lag is never hidden. When Yahoo fails or
// returns nothing usable, callers fall back to unknown — never to
// invented holders.
//
// The panel never fetches Yahoo holders itself (scheduler-only in the
// engine; getHolders is cache-only). Only the payload parser remains,
// for validating scheduler-produced cache rows; the old UI fetch path
// (crumb session + fetchHolders) was removed as dead code.

export interface InstitutionHolder {
  organization: string;
  /** Quarterly report date (YYYY-MM-DD) from Yahoo, lagged — not live. */
  reportDate: string | null;
  /** Fraction of shares outstanding held (0.0796 = 7.96%). */
  pctHeld: number | null;
  /** Shares held. */
  position: number | null;
  /** Position value in USD as reported by Yahoo. */
  value: number | null;
  /** Change vs prior report, fraction (-0.0051 = -0.51%). */
  pctChange: number | null;
}

export interface HoldersBreakdown {
  insidersPct: number | null;
  institutionsPct: number | null;
  institutionsFloatPct: number | null;
  institutionsCount: number | null;
}

export interface HoldersData {
  /** Latest institution reportDate in the response (YYYY-MM-DD). */
  reportDate: string | null;
  /** Earliest institution reportDate, when rows span more than one. */
  earliestReportDate: string | null;
  breakdown: HoldersBreakdown | null;
  institutions: InstitutionHolder[];
}

function rawNum(v: unknown): number | null {
  if (v && typeof v === "object") {
    const raw = (v as Record<string, unknown>)["raw"];
    return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
  }
  return null;
}

function reportDateOf(v: unknown): string | null {
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    if (typeof o["fmt"] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(o["fmt"])) {
      return o["fmt"];
    }
    const raw = o["raw"];
    if (typeof raw === "number" && Number.isFinite(raw) && raw > 0) {
      return new Date(raw * 1000).toISOString().slice(0, 10);
    }
  }
  return null;
}

/** Pure parser for a quoteSummary response body; null when unusable. */
export function parseHolders(body: unknown): HoldersData | null {
  const root = (body as { quoteSummary?: unknown } | null)?.quoteSummary as
    | { result?: unknown; error?: unknown }
    | undefined;
  if (!root || root.error) return null;
  const result = Array.isArray(root.result) ? root.result[0] : undefined;
  if (!result || typeof result !== "object") return null;
  const r = result as Record<string, unknown>;

  const io = r["institutionOwnership"] as
    | { ownershipList?: unknown }
    | undefined;
  const list = Array.isArray(io?.ownershipList) ? io.ownershipList : [];
  const institutions: InstitutionHolder[] = [];
  for (const entry of list) {
    if (!entry || typeof entry !== "object") continue;
    const e = entry as Record<string, unknown>;
    const organization =
      typeof e["organization"] === "string" ? e["organization"].trim() : "";
    if (!organization) continue;
    institutions.push({
      organization,
      reportDate: reportDateOf(e["reportDate"]),
      pctHeld: rawNum(e["pctHeld"]),
      position: rawNum(e["position"]),
      value: rawNum(e["value"]),
      pctChange: rawNum(e["pctChange"]),
    });
  }

  const mh = r["majorHoldersBreakdown"] as Record<string, unknown> | undefined;
  const breakdown: HoldersBreakdown | null = mh
    ? {
        insidersPct: rawNum(mh["insidersPercentHeld"]),
        institutionsPct: rawNum(mh["institutionsPercentHeld"]),
        institutionsFloatPct: rawNum(mh["institutionsFloatPercentHeld"]),
        institutionsCount: rawNum(mh["institutionsCount"]),
      }
    : null;
  const hasBreakdown =
    breakdown !== null &&
    (breakdown.institutionsPct !== null ||
      breakdown.insidersPct !== null ||
      breakdown.institutionsCount !== null);

  if (institutions.length === 0 && !hasBreakdown) return null;

  const dates = institutions
    .map((i) => i.reportDate)
    .filter((d): d is string => d !== null)
    .sort();
  return {
    reportDate: dates[dates.length - 1] ?? null,
    earliestReportDate:
      dates.length > 0 && dates[0] !== dates[dates.length - 1]
        ? (dates[0] ?? null)
        : null,
    breakdown: hasBreakdown ? breakdown : null,
    institutions,
  };
}
