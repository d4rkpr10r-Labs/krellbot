import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, createLastRunsHttpClient } from "./client";

/** ``GET /api/v1/paper/left-in-place``: what each stopped paper run left in its wallet (fixture data). */

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const ETH = {
  venue: "coinbase",
  pair: "ETH-USD",
  pack_id: "eth-breakout",
  left_in_place: { asset: "ETH", qty: "0.16856", stop: "1634.10" },
};
const SOL = {
  venue: "kraken",
  pair: "SOLUSD",
  pack_id: "mode-dca",
  left_in_place: { asset: "SOL", qty: "3.06676", stop: null },
};

describe("the runs client's listLeftInPlace", () => {
  it("reads every stopped run's leftovers with the session, keeping the exact strings", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ schema_version: "1", mode: "paper", runs: [ETH, SOL] }));
    vi.stubGlobal("fetch", fetchMock);

    const runs = await createLastRunsHttpClient().listLeftInPlace();

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/left-in-place");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(runs).toEqual([ETH, SOL]);
  });

  it("drops a malformed row rather than guess a position", async () => {
    const malformed = [
      { ...ETH, left_in_place: { asset: "ETH", qty: 0.16856, stop: null } },
      { ...ETH, left_in_place: { asset: "ETH", qty: "0.16856", stop: "-1" } },
      { ...ETH, pack_id: undefined },
      { ...ETH, left_in_place: null },
    ];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ runs: [...malformed, SOL] })));

    expect(await createLastRunsHttpClient().listLeftInPlace()).toEqual([SOL]);
  });

  it("throws when the read is refused", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "session required" }, 403)));

    await expect(createLastRunsHttpClient().listLeftInPlace()).rejects.toThrow(/left-in-place/);
  });
});

describe("the status client's getLeftInPlace", () => {
  it("returns only the stopped runs on the market asked for", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ runs: [ETH, SOL] })));

    const client = createHttpClient();

    expect(await client.getLeftInPlace({ venue: "coinbase", pair: "ETH-USD" })).toEqual([ETH]);
    // Paper status reads one market's leftovers only after a stop; it never lists them all.
    expect("listLeftInPlace" in client).toBe(false);
  });
});
