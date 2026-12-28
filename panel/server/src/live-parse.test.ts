import { describe, expect, test } from "bun:test";
import {
  mergeMovers,
  moverFetchedAtByList,
  parseCnnPayload,
  type LiveMoverRowPayload,
  type LiveMoversPayload,
} from "./live-parse";

const row = (symbol: string): LiveMoverRowPayload => ({
  symbol,
  name: symbol,
  close: 10,
  dayChangePct: 1,
  volume: 100,
});

describe("parseCnnPayload", () => {
  test("missing previous_* fields stay null, never the current score", () => {
    const cnn = parseCnnPayload(
      {
        fear_and_greed: {
          score: 54.26,
          rating: "neutral",
          timestamp: "2026-12-22T08:18:01+00:00",
          previous_close: 40.14,
          // previous_1_week / _month / _year absent
        },
        fear_and_greed_historical: { data: [] },
      },
      "2026-12-22T09:00:00.000Z",
    );
    expect(cnn.score).toBe(54.26);
    expect(cnn.previousClose).toBe(40.14);
    expect(cnn.previous1Week).toBeNull();
    expect(cnn.previous1Month).toBeNull();
    expect(cnn.previous1Year).toBeNull();
  });
  test("non-numeric previous_* is unknown too; present values round", () => {
    const cnn = parseCnnPayload(
      {
        fear_and_greed: {
          score: 10,
          timestamp: "2026-12-22T00:00:00Z",
          previous_close: "9",
          previous_1_week: 8.005,
          previous_1_month: null,
          previous_1_year: 7,
        },
      },
      "2026-12-22T09:00:00.000Z",
    );
    expect(cnn.previousClose).toBeNull();
    expect(cnn.previous1Month).toBeNull();
    expect(cnn.previous1Year).toBe(7);
  });
  test("missing score/timestamp still throws", () => {
    expect(() => parseCnnPayload({}, "t")).toThrow();
  });
});

describe("mergeMovers per-list fetchedAt honesty", () => {
  const prev: LiveMoversPayload = {
    gainers: [row("AAA")],
    losers: [row("BBB")],
    volume: [row("CCC")],
    fetchedAt: "2026-12-20T00:00:00.000Z",
    fetchedAtByList: {
      gainers: "2026-12-20T00:00:00.000Z",
      losers: "2026-12-20T00:00:00.000Z",
      volume: "2026-12-20T00:00:00.000Z",
    },
    source: "Yahoo",
  };
  test("partial refresh: failed list keeps rows and its old timestamp", () => {
    const { movers, updated } = mergeMovers(
      prev,
      { gainers: [row("ZZZ")], losers: null, volume: [row("YYY")] },
      "2026-12-22T00:00:00.000Z",
      "Yahoo",
    );
    expect(updated).toBe(2);
    expect(movers?.gainers[0]?.symbol).toBe("ZZZ");
    expect(movers?.losers[0]?.symbol).toBe("BBB");
    expect(movers?.fetchedAtByList.gainers).toBe("2026-12-22T00:00:00.000Z");
    expect(movers?.fetchedAtByList.volume).toBe("2026-12-22T00:00:00.000Z");
    expect(movers?.fetchedAtByList.losers).toBe("2026-12-20T00:00:00.000Z");
  });
  test("first refresh partial: never-fetched list is empty with null time", () => {
    const { movers, updated } = mergeMovers(
      null,
      { gainers: [row("AAA")], losers: null, volume: null },
      "2026-12-22T00:00:00.000Z",
      "Yahoo",
    );
    expect(updated).toBe(1);
    expect(movers?.losers).toEqual([]);
    expect(movers?.fetchedAtByList.losers).toBeNull();
    expect(movers?.fetchedAtByList.volume).toBeNull();
  });
  test("total failure returns previous untouched", () => {
    const { movers, updated } = mergeMovers(
      prev,
      { gainers: null, losers: null, volume: null },
      "2026-12-22T00:00:00.000Z",
      "Yahoo",
    );
    expect(updated).toBe(0);
    expect(movers).toBe(prev);
  });
  test("legacy stored payload without per-list times falls back honestly", () => {
    const legacy = { ...prev, fetchedAtByList: undefined, losers: [] };
    const times = moverFetchedAtByList(
      legacy as unknown as LiveMoversPayload,
    );
    expect(times.gainers).toBe(prev.fetchedAt);
    expect(times.losers).toBeNull();
  });
});
