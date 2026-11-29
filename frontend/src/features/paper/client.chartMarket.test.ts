import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

const SOL_CHART = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SOLUSD",
  mode: "paper",
  pack_id: "mode-dca",
  starting_cash: "1000",
  pnl: [{ ts_ms: 1, value: "-1.25" }],
  position: [{ ts_ms: 1, qty: "3.06676" }],
  marks: [],
};

describe("createHttpClient getChart for one strategy", () => {
  it("asks for the strategy's venue and pair", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(SOL_CHART));
    vi.stubGlobal("fetch", fetchMock);

    const chart = await createHttpClient().getChart({ venue: "kraken", pair: "SOLUSD" });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/chart?venue=kraken&pair=SOLUSD");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(chart.pair).toBe("SOLUSD");
    expect(chart.position).toEqual([{ ts_ms: 1, qty: "3.06676" }]);
  });

  it("keeps the old address when no strategy is named", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(SOL_CHART));
    vi.stubGlobal("fetch", fetchMock);

    await createHttpClient().getChart();

    expect((fetchMock.mock.calls[0] as [string])[0]).toBe("/api/v1/paper/chart");
  });

  it("encodes a pair with a dash or slash", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ ...SOL_CHART, venue: "coinbase", pair: "ETH-USD" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await createHttpClient().getChart({ venue: "coinbase", pair: "ETH/USD" });

    expect((fetchMock.mock.calls[0] as [string])[0]).toBe(
      "/api/v1/paper/chart?venue=coinbase&pair=ETH%2FUSD",
    );
  });

  it("says why a market that isn't armed has no chart", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(
          { schema_version: "1", code: "not_armed", detail: "No strategy is armed on this venue and pair." },
          400,
        ),
      ),
    );

    await expect(
      createHttpClient().getChart({ venue: "kraken", pair: "BTCUSDT" }),
    ).rejects.toThrow("No strategy is armed on this venue and pair.");
  });

  it("falls back to the status code when a refusal has no detail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        json: async () => {
          throw new Error("not json");
        },
      } as unknown as Response),
    );

    await expect(createHttpClient().getChart()).rejects.toThrow("paper chart failed: 503");
  });
});
