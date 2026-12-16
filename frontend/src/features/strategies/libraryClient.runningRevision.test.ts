/**
 * The library client reads which saved revision each armed run of a strategy
 * uses: the armed records from `GET /api/v1/paper/armed` (its closed shape,
 * unchanged), then `GET /api/v1/strategies/running-revision` for each record
 * of that strategy. Reads only, with the session cookie and CSRF header the
 * other library reads send.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createLibraryClient } from "./libraryClient";

afterEach(() => {
  vi.unstubAllGlobals();
});

const RUNNING_ID = "a".repeat(64);

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

const armed = {
  schema_version: "1",
  armed: true,
  records: [
    { venue: "kraken", pair: "SUIUSD", mode: "paper", pack_id: "trend-follow", entries_paused: false },
    { venue: "kraken", pair: "ETHUSD", mode: "paper", pack_id: "other-strategy", entries_paused: false },
    { venue: "coinbase", pair: "SUI-USD", mode: "live", pack_id: "trend-follow", entries_paused: false },
  ],
};

function answer(venue: string, pair: string, mode: string, revisionId: string | null): Record<string, unknown> {
  return {
    schema_version: "1",
    venue,
    pair,
    mode,
    pack_id: "trend-follow",
    revision_id: revisionId,
    reason: revisionId === null ? "not a saved revision" : null,
  };
}

function routeFetch(routes: Record<string, Response>) {
  return vi.fn((url: string) => {
    const response = routes[url];
    if (!response) {
      return Promise.reject(new Error(`unexpected ${url}`));
    }
    return Promise.resolve(response);
  });
}

describe("libraryClient — listRunning", () => {
  it("asks for the running revision of each armed record of the strategy, and only those", async () => {
    const fetchMock = routeFetch({
      "/api/v1/paper/armed": jsonResponse(200, armed),
      "/api/v1/strategies/running-revision?venue=kraken&pair=SUIUSD": jsonResponse(
        200,
        answer("kraken", "SUIUSD", "paper", RUNNING_ID),
      ),
      "/api/v1/strategies/running-revision?venue=coinbase&pair=SUI-USD": jsonResponse(
        200,
        answer("coinbase", "SUI-USD", "live", null),
      ),
    });
    vi.stubGlobal("fetch", fetchMock);

    const runs = await createLibraryClient().listRunning!("trend-follow");

    expect(runs).toEqual([
      { venue: "kraken", pair: "SUIUSD", mode: "paper", revision_id: RUNNING_ID, reason: null },
      { venue: "coinbase", pair: "SUI-USD", mode: "live", revision_id: null, reason: "not a saved revision" },
    ]);
    const urls = fetchMock.mock.calls.map((call) => call[0]);
    expect(urls).not.toContain("/api/v1/strategies/running-revision?venue=kraken&pair=ETHUSD");
    for (const call of fetchMock.mock.calls) {
      const init = (call as unknown as [string, RequestInit])[1];
      expect(init.method).toBe("GET");
      expect(init.credentials).toBe("include");
      expect(Object.keys(init.headers as Record<string, string>)).toEqual(["X-Krellbot-CSRF"]);
    }
  });

  it("drops a record disarmed, or armed with another strategy, between the two reads", async () => {
    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/api/v1/paper/armed": jsonResponse(200, armed),
        "/api/v1/strategies/running-revision?venue=kraken&pair=SUIUSD": jsonResponse(404, {
          schema_version: "1",
          code: "not_armed",
          message: "not armed: kraken SUIUSD",
        }),
        "/api/v1/strategies/running-revision?venue=coinbase&pair=SUI-USD": jsonResponse(200, {
          ...answer("coinbase", "SUI-USD", "paper", RUNNING_ID),
          pack_id: "someone-else",
        }),
      }),
    );

    expect(await createLibraryClient().listRunning!("trend-follow")).toEqual([]);
  });

  it("drops an answer about another venue or pair than the one it asked about", async () => {
    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/api/v1/paper/armed": jsonResponse(200, armed),
        "/api/v1/strategies/running-revision?venue=kraken&pair=SUIUSD": jsonResponse(
          200,
          answer("kraken", "ETHUSD", "paper", RUNNING_ID),
        ),
        "/api/v1/strategies/running-revision?venue=coinbase&pair=SUI-USD": jsonResponse(
          200,
          answer("kraken", "SUI-USD", "live", RUNNING_ID),
        ),
      }),
    );

    expect(await createLibraryClient().listRunning!("trend-follow")).toEqual([]);
  });

  it("names no revision from an answer that does not carry a revision id", async () => {
    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/api/v1/paper/armed": jsonResponse(200, { ...armed, records: [armed.records[0]] }),
        "/api/v1/strategies/running-revision?venue=kraken&pair=SUIUSD": jsonResponse(200, {
          ...answer("kraken", "SUIUSD", "paper", RUNNING_ID),
          revision_id: 42,
          reason: null,
        }),
      }),
    );

    expect(await createLibraryClient().listRunning!("trend-follow")).toEqual([
      { venue: "kraken", pair: "SUIUSD", mode: "paper", revision_id: null, reason: null },
    ]);
  });

  it("fails when either read fails, rather than reporting nothing running", async () => {
    vi.stubGlobal("fetch", routeFetch({ "/api/v1/paper/armed": jsonResponse(500, {}) }));
    await expect(createLibraryClient().listRunning!("trend-follow")).rejects.toThrow("armed list failed: 500");

    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/api/v1/paper/armed": jsonResponse(200, armed),
        "/api/v1/strategies/running-revision?venue=kraken&pair=SUIUSD": jsonResponse(500, {}),
        "/api/v1/strategies/running-revision?venue=coinbase&pair=SUI-USD": jsonResponse(
          200,
          answer("coinbase", "SUI-USD", "live", null),
        ),
      }),
    );
    await expect(createLibraryClient().listRunning!("trend-follow")).rejects.toThrow("running revision read failed: 500");
  });

  it("encodes the venue and pair it asks about", async () => {
    const fetchMock = routeFetch({
      "/api/v1/paper/armed": jsonResponse(200, {
        ...armed,
        records: [{ venue: "kraken", pair: "A&B=C", mode: "paper", pack_id: "trend-follow", entries_paused: false }],
      }),
      "/api/v1/strategies/running-revision?venue=kraken&pair=A%26B%3DC": jsonResponse(
        200,
        answer("kraken", "A&B=C", "paper", null),
      ),
    });
    vi.stubGlobal("fetch", fetchMock);

    const runs = await createLibraryClient().listRunning!("trend-follow");

    expect(runs.map((row) => row.pair)).toEqual(["A&B=C"]);
  });
});
