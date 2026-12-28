// Pure parsing/merging for the manual live refresh (CNN Fear & Greed +
// Yahoo whole-market mover lists), split out of actions.ts so the
// honesty rules are unit-testable without the space runtime:
//
// - CNN previous close / 1 week / 1 month / 1 year: a field the payload
//   does not carry stays null (unknown). It is NEVER backfilled with the
//   current score, which would fabricate a flat history.
// - Mover lists merge per list: a list whose fetch failed keeps its
//   previous rows AND its previous fetchedAt; only a list that actually
//   refreshed gets the new timestamp. A list never fetched has
//   fetchedAt null and empty rows, labelled as such by the client.

const round2 = (n: number) => Math.round(n * 100) / 100;

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export interface LiveCnnPayload {
  score: number;
  rating: string;
  timestamp: string;
  previousClose: number | null;
  previous1Week: number | null;
  previous1Month: number | null;
  previous1Year: number | null;
  history90: { date: string; score: number }[];
  fetchedAt: string;
}

export function parseCnnPayload(
  body: unknown,
  fetchedAt: string,
): LiveCnnPayload {
  const b = (body ?? {}) as {
    fear_and_greed?: Record<string, unknown>;
    fear_and_greed_historical?: { data?: { x?: unknown; y?: unknown }[] };
  };
  const fg = b.fear_and_greed ?? {};
  const score = num(fg["score"]);
  const timestamp = typeof fg["timestamp"] === "string" ? fg["timestamp"] : "";
  if (score === null || !timestamp) {
    throw new Error("CNN 回應缺少 score/timestamp");
  }
  const byDate = new Map<string, number>();
  for (const p of b.fear_and_greed_historical?.data ?? []) {
    const x = num(p.x);
    const y = num(p.y);
    if (x === null || y === null) continue;
    byDate.set(new Date(x).toISOString().slice(0, 10), round2(y));
  }
  const history90 = [...byDate.entries()]
    .sort(([a], [c]) => a.localeCompare(c))
    .slice(-90)
    .map(([date, s]) => ({ date, score: s }));
  const prev = (key: string): number | null => {
    const v = num(fg[key]);
    return v === null ? null : round2(v);
  };
  return {
    score: round2(score),
    rating: typeof fg["rating"] === "string" ? fg["rating"] : "",
    timestamp,
    previousClose: prev("previous_close"),
    previous1Week: prev("previous_1_week"),
    previous1Month: prev("previous_1_month"),
    previous1Year: prev("previous_1_year"),
    history90,
    fetchedAt,
  };
}

export interface LiveMoverRowPayload {
  symbol: string;
  name: string;
  close: number;
  dayChangePct: number | null;
  volume: number | null;
}

export type MoverListKey = "gainers" | "losers" | "volume";
export const MOVER_LIST_KEYS: MoverListKey[] = ["gainers", "losers", "volume"];

export interface LiveMoversPayload {
  gainers: LiveMoverRowPayload[];
  losers: LiveMoverRowPayload[];
  volume: LiveMoverRowPayload[];
  /** Latest per-list fetchedAt (kept for older clients / summary text). */
  fetchedAt: string;
  /** Per-list success time; null = that list has never been fetched. */
  fetchedAtByList: Record<MoverListKey, string | null>;
  source: string;
}

/** Per-list fetchedAt of a stored payload, tolerating rows persisted
 *  before fetchedAtByList existed (their single fetchedAt is the best
 *  available label for every list they carry). */
export function moverFetchedAtByList(
  movers: Partial<LiveMoversPayload> | null | undefined,
): Record<MoverListKey, string | null> {
  const out = {} as Record<MoverListKey, string | null>;
  for (const key of MOVER_LIST_KEYS) {
    out[key] =
      movers?.fetchedAtByList?.[key] ??
      (movers && (movers[key]?.length ?? 0) > 0
        ? (movers.fetchedAt ?? null)
        : null);
  }
  return out;
}

/**
 * Merge one refresh round into the previous movers payload.
 * `fresh[key]` is the newly fetched rows, or null when that list's
 * fetch failed. Returns null when nothing was ever fetched.
 */
export function mergeMovers(
  previous: LiveMoversPayload | null,
  fresh: Record<MoverListKey, LiveMoverRowPayload[] | null>,
  fetchedAt: string,
  source: string,
): { movers: LiveMoversPayload | null; updated: number } {
  const prevTimes = moverFetchedAtByList(previous);
  const lists = {} as Record<MoverListKey, LiveMoverRowPayload[]>;
  const times = {} as Record<MoverListKey, string | null>;
  let updated = 0;
  for (const key of MOVER_LIST_KEYS) {
    const rows = fresh[key];
    if (rows !== null) {
      lists[key] = rows;
      times[key] = fetchedAt;
      updated += 1;
    } else {
      lists[key] = previous?.[key] ?? [];
      times[key] = prevTimes[key];
    }
  }
  if (updated === 0) return { movers: previous, updated };
  const known = MOVER_LIST_KEYS.map((k) => times[k]).filter(
    (t): t is string => t !== null,
  ).sort();
  return {
    movers: {
      ...lists,
      fetchedAt: known[known.length - 1] ?? fetchedAt,
      fetchedAtByList: times,
      source,
    },
    updated,
  };
}
