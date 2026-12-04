/**
 * Load price data (M46.A8): one `data.fetch_history` job for the market's
 * last closed bars, followed to its end, then what it stored. `fetch` is a
 * fake; nothing leaves this computer.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { PRICE_DATA_BARS, canLoadPriceData, loadPriceData } from "./guidedEngine";

type Call = { url: string; init: RequestInit | undefined };

function answer(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function fakeFetch(answers: Array<(call: Call) => Response>): { calls: Call[] } {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const call = { url, init };
      calls.push(call);
      const next = answers.shift();
      if (next === undefined) {
        throw new Error(`unexpected fetch ${url}`);
      }
      return next(call);
    }),
  );
  return { calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Load price data", () => {
  it("posts one fetch for the last closed bars, follows the job, and says what it stored", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-12-04T12:00:00Z"));
    const { calls } = fakeFetch([
      () => answer(200, { id: "job-1", state: "queued" }),
      () => answer(200, { id: "job-1", state: "running" }),
      () => answer(200, { id: "job-1", state: "succeeded" }),
      () => answer(200, { dataset_id: "d", dataset_csv: "d.csv", host: "api.kraken.com", rows: 100 }),
    ]);

    const pending = loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "4h");
    await vi.runAllTimersAsync();
    await expect(pending).resolves.toEqual({ status: "stored", rows: 100, host: "api.kraken.com" });

    expect(calls.map((c) => c.url)).toEqual([
      "/api/v1/data/jobs",
      "/api/v1/jobs/job-1",
      "/api/v1/jobs/job-1",
      "/api/v1/jobs/job-1/dataset",
    ]);
    const post = calls[0].init;
    expect(post?.method).toBe("POST");
    expect(post?.credentials).toBe("include");
    expect((post?.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect((post?.headers as Record<string, string>)).toHaveProperty("X-Krellbot-CSRF");
    const now = Date.parse("2026-12-04T12:00:00Z");
    expect(JSON.parse(String(post?.body))).toEqual({
      kind: "data.fetch_history",
      correlation_id: "guided-price-data",
      venue: "kraken",
      pair: "SOLUSD",
      timeframe: "4h",
      from_ms: now - PRICE_DATA_BARS * 14_400_000,
      to_ms: now,
    });
  });

  it("says a refusal in the server's own words", async () => {
    fakeFetch([() => answer(400, { code: "history_pair_invalid", message: "Write the Kraken pair in capitals, like XBTUSD." })]);

    await expect(loadPriceData({ venue: "kraken", pair: "sol" }, "1h")).resolves.toEqual({
      status: "failed",
      message: "Write the Kraken pair in capitals, like XBTUSD.",
    });
  });

  it("says why a job failed in its own words", async () => {
    fakeFetch([
      () => answer(200, { id: "job-2", state: "queued" }),
      () =>
        answer(200, {
          id: "job-2",
          state: "failed",
          error: { code: "history_host_unreachable", message: "api.coinbase.com could not be reached. Nothing was stored." },
        }),
    ]);

    await expect(loadPriceData({ venue: "coinbase", pair: "SOL-USD" }, "1d")).resolves.toEqual({
      status: "failed",
      message: "api.coinbase.com could not be reached. Nothing was stored.",
    });
  });

  it("says the workstation did not answer when the post throws", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "failed",
      message: "The workstation did not answer. Nothing was loaded.",
    });
  });

  it("stores without a bar count when the dataset read names none", async () => {
    fakeFetch([
      () => answer(200, { id: "job-3", state: "succeeded" }),
      () => answer(200, { id: "job-3", state: "succeeded" }),
      () => answer(404, {}),
    ]);

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "stored",
      rows: null,
      host: "api.kraken.com",
    });
  });

  it("offers a load only for a venue and timeframe the fetch serves", () => {
    expect(canLoadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).toBe(true);
    expect(canLoadPriceData({ venue: "coinbase", pair: "SOL-USD" }, "1d")).toBe(true);
    expect(canLoadPriceData({ venue: "bybit", pair: "SOLUSDT" }, "1h")).toBe(false);
    expect(canLoadPriceData({ venue: "kraken", pair: "SOLUSD" }, "15m")).toBe(false);
  });
});
