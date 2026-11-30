/**
 * The paper client reads one run's daily loss limit from
 * `GET /api/v1/paper/daily-loss-limit` (M39.36), so every screen that shows
 * new buys reads the hold from the same engine read Paper status shows.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

describe("getDailyLossLimit", () => {
  it("reads the selected run's limit and hold, quoting the engine's strings", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SOLUSD",
        mode: "paper",
        daily_loss_limit_pct: "5",
        starting_cash: "1000",
        limit_amount: "50",
        day: "2026-11-29",
        day_open: "1000",
        day_low: "882.6429752",
        equity: "882.6429752",
        code: "daily_loss_limit",
        reason: null,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const read = await createHttpClient().getDailyLossLimit({ venue: "kraken", pair: "SOLUSD" });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/daily-loss-limit?venue=kraken&pair=SOLUSD");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(read).toEqual({
      schema_version: "1",
      armed: true,
      venue: "kraken",
      pair: "SOLUSD",
      mode: "paper",
      daily_loss_limit_pct: "5",
      limit_amount: "50",
      code: "daily_loss_limit",
      reason: null,
    });
  });

  it("reads an unarmed market as not armed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ schema_version: "1", armed: false })));
    const read = await createHttpClient().getDailyLossLimit({ venue: "kraken", pair: "SOLUSD" });
    expect(read).toEqual({ schema_version: "1", armed: false });
  });

  it("refuses another market's answer and a failed read", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ schema_version: "1", armed: true, venue: "binance", pair: "BTCUSDT" })),
    );
    await expect(createHttpClient().getDailyLossLimit({ venue: "kraken", pair: "SOLUSD" })).rejects.toThrow();

    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 503)));
    await expect(createHttpClient().getDailyLossLimit({ venue: "kraken", pair: "SOLUSD" })).rejects.toThrow(
      "daily loss limit read failed: 503",
    );
  });
});
