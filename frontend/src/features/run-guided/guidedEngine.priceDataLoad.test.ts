/**
 * Load price data (M46.A8): one `data.fetch_history` job for the market's
 * last closed bars, followed to its end, then what it stored.
 *
 * - The window starts on a bar boundary, so the fetch keeps all 100 bars
 *   however far into the forming bar the press comes.
 * - A succeeded job is `stored` only when its dataset reads back. A dataset
 *   no longer on record fails (only a new load helps); a read that fails is
 *   `unconfirmed`, and Check again reads the same job.
 * - Following stops after `PRICE_DATA_WAIT_MS` or when the signal aborts,
 *   with the job `unconfirmed`, even while a read is waiting on an answer
 *   that never comes: each read carries the deadline and the signal.
 *
 * `fetch` is a fake; nothing leaves this computer.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  PRICE_DATA_BARS,
  PRICE_DATA_READ_MS,
  PRICE_DATA_WAIT_MS,
  canLoadPriceData,
  checkPriceData,
  loadPriceData,
  priceDataWindow,
} from "./guidedEngine";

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

/** An answer that never comes, unless the request's signal aborts it. */
function never(init: RequestInit | undefined): Promise<Response> {
  return new Promise((_resolve, reject) => {
    const signal = init?.signal;
    if (signal === undefined || signal === null) {
      return;
    }
    const abort = (): void => reject(new DOMException("The operation was aborted.", "AbortError"));
    if (signal.aborted) {
      abort();
    } else {
      signal.addEventListener("abort", abort, { once: true });
    }
  });
}

/** `fetch` that answers the post with `job`, and hangs on every job and dataset read until aborted. */
function hangingReads(job: string, hang: (url: string) => boolean): { calls: Call[] } {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (hang(url)) {
        return never(init);
      }
      return url === "/api/v1/data/jobs"
        ? answer(200, { id: job, state: "queued" })
        : answer(200, { id: job, state: "succeeded" });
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

  it("asks for the 100 bars that closed before a press between closes, and the fetch keeps them all", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const pressed = Date.parse("2026-12-04T13:37:15Z");
    vi.setSystemTime(pressed);
    const { calls } = fakeFetch([() => answer(400, { message: "stop here" })]);

    await loadPriceData({ venue: "coinbase", pair: "SOL-USD" }, "4h");

    const bar = 14_400_000;
    const body = JSON.parse(String(calls[0].init?.body)) as { from_ms: number; to_ms: number };
    const lastClose = Date.parse("2026-12-04T12:00:00Z");
    expect(body).toMatchObject({ from_ms: lastClose - PRICE_DATA_BARS * bar, to_ms: pressed });
    // The fetch's own rule (`history_fetch._closed_in_window`): a bar is kept
    // when it starts inside the window and has closed by the time it runs.
    const starts = Array.from({ length: 200 }, (_, i) => lastClose - (150 - i) * bar);
    const kept = starts.filter((ts) => body.from_ms <= ts && ts <= body.to_ms && ts + bar <= pressed);
    expect(kept).toHaveLength(PRICE_DATA_BARS);
    expect(kept[0]).toBe(lastClose - PRICE_DATA_BARS * bar);
    expect(kept[kept.length - 1]).toBe(lastClose - bar);
  });

  it("starts the window on the press itself when it lands on a close", () => {
    const close = Date.parse("2026-12-04T12:00:00Z");
    expect(priceDataWindow(close, 3_600_000)).toEqual({ from_ms: close - PRICE_DATA_BARS * 3_600_000, to_ms: close });
    expect(priceDataWindow(close + 1, 3_600_000)).toEqual({
      from_ms: close - PRICE_DATA_BARS * 3_600_000,
      to_ms: close + 1,
    });
    expect(priceDataWindow(close - 1, 3_600_000).from_ms).toBe(close - (PRICE_DATA_BARS + 1) * 3_600_000);
  });

  it("stores without a bar count when the dataset read names none", async () => {
    fakeFetch([
      () => answer(200, { id: "job-3", state: "succeeded" }),
      () => answer(200, { id: "job-3", state: "succeeded" }),
      () => answer(200, { dataset_id: "d", host: "api.kraken.com" }),
    ]);

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "stored",
      rows: null,
      host: "api.kraken.com",
    });
  });

  it("never says loaded when a finished job's dataset is no longer on record", async () => {
    fakeFetch([
      () => answer(200, { id: "job-4", state: "queued" }),
      () => answer(200, { id: "job-4", state: "succeeded" }),
      () => answer(404, { code: "dataset_unavailable", message: "That dataset is no longer available." }),
    ]);

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "failed",
      message: "The load finished, but Krellbot can't find the prices it saved.",
    });
  });

  it.each([
    ["the dataset read answers 500", () => answer(500, { message: "boom" })],
    ["the dataset read answers no record", () => answer(200, ["not", "a", "record"])],
    [
      "the dataset read throws",
      () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ])("leaves a finished job unconfirmed, for Check again, when %s", async (_why, datasetAnswer) => {
    fakeFetch([
      () => answer(200, { id: "job-5", state: "queued" }),
      () => answer(200, { id: "job-5", state: "succeeded" }),
      datasetAnswer,
    ]);

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "unconfirmed",
      reason: "unreadable",
      jobId: "job-5",
      host: "api.kraken.com",
    });
  });

  it("leaves a job unconfirmed when its state can't be read, instead of failing it", async () => {
    fakeFetch([() => answer(200, { id: "job-6", state: "queued" }), () => answer(502, {})]);

    await expect(loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).resolves.toEqual({
      status: "unconfirmed",
      reason: "unreadable",
      jobId: "job-6",
      host: "api.kraken.com",
    });
  });

  it("fails a job the workstation no longer knows, since checking it again can't help", async () => {
    fakeFetch([() => answer(404, { code: "not_found", message: "job not found" })]);

    await expect(checkPriceData("job-gone", "api.kraken.com")).resolves.toEqual({
      status: "failed",
      message: "Krellbot no longer has this load (the workstation may have restarted).",
    });
  });

  it("stops following a job still running after the wait, and leaves it for Check again", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    vi.setSystemTime(Date.parse("2026-12-04T12:00:00Z"));
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        calls.push(url);
        return url === "/api/v1/data/jobs"
          ? answer(200, { id: "job-7", state: "queued" })
          : answer(200, { id: "job-7", state: "running" });
      }),
    );

    const pending = loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h");
    await vi.advanceTimersByTimeAsync(PRICE_DATA_WAIT_MS + 1_000);
    await expect(pending).resolves.toEqual({
      status: "unconfirmed",
      reason: "running",
      jobId: "job-7",
      host: "api.kraken.com",
    });

    const reads = calls.length;
    await vi.advanceTimersByTimeAsync(PRICE_DATA_WAIT_MS);
    expect(calls.length).toBe(reads);
    expect(calls.filter((url) => url === "/api/v1/data/jobs")).toHaveLength(1);
    expect(calls.every((url) => url === "/api/v1/data/jobs" || url === "/api/v1/jobs/job-7")).toBe(true);
  });

  it("stops following when its signal aborts, and reads nothing more", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        calls.push(url);
        return url === "/api/v1/data/jobs"
          ? answer(200, { id: "job-8", state: "queued" })
          : answer(200, { id: "job-8", state: "running" });
      }),
    );
    const controller = new AbortController();

    const pending = loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h", controller.signal);
    await vi.advanceTimersByTimeAsync(600);
    controller.abort();
    await expect(pending).resolves.toEqual({
      status: "unconfirmed",
      reason: "running",
      jobId: "job-8",
      host: "api.kraken.com",
    });

    const reads = calls.length;
    await vi.advanceTimersByTimeAsync(PRICE_DATA_WAIT_MS);
    expect(calls.length).toBe(reads);
  });

  it("stops a job read that never answers at the deadline, and leaves the job for Check again", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const { calls } = hangingReads("job-10", (url) => url === "/api/v1/jobs/job-10");

    const pending = loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h");
    await vi.advanceTimersByTimeAsync(PRICE_DATA_WAIT_MS - 1_000);
    const stuck = calls[calls.length - 1];
    expect(stuck.url).toBe("/api/v1/jobs/job-10");
    expect(stuck.init?.signal?.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(1_000);
    await expect(pending).resolves.toEqual({
      status: "unconfirmed",
      reason: "running",
      jobId: "job-10",
      host: "api.kraken.com",
    });
    expect(stuck.init?.signal?.aborted).toBe(true);
    expect(calls.filter((c) => c.url === "/api/v1/data/jobs")).toHaveLength(1);
  });

  it("stops a job read that never answers when the person leaves, before the deadline", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const { calls } = hangingReads("job-11", (url) => url === "/api/v1/jobs/job-11");
    const controller = new AbortController();

    const pending = checkPriceData("job-11", "api.kraken.com", controller.signal);
    await vi.advanceTimersByTimeAsync(5_000);
    controller.abort();
    await expect(pending).resolves.toEqual({
      status: "unconfirmed",
      reason: "running",
      jobId: "job-11",
      host: "api.kraken.com",
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].init?.signal?.aborted).toBe(true);
  });

  it("stops a dataset read that never answers, and leaves the finished job for Check again", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const { calls } = hangingReads("job-12", (url) => url === "/api/v1/jobs/job-12/dataset");

    const pending = loadPriceData({ venue: "coinbase", pair: "SOL-USD" }, "1h");
    await vi.advanceTimersByTimeAsync(PRICE_DATA_READ_MS);
    await expect(pending).resolves.toEqual({
      status: "unconfirmed",
      reason: "unreadable",
      jobId: "job-12",
      host: "api.coinbase.com",
    });
    expect(calls.map((c) => c.url)).toEqual(["/api/v1/data/jobs", "/api/v1/jobs/job-12", "/api/v1/jobs/job-12/dataset"]);
    expect(calls[2].init?.signal?.aborted).toBe(true);
  });

  it("stops a post that never answers, and says so without claiming nothing was loaded", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const { calls } = hangingReads("job-13", (url) => url === "/api/v1/data/jobs");

    const pending = loadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h");
    await vi.advanceTimersByTimeAsync(PRICE_DATA_READ_MS);
    await expect(pending).resolves.toEqual({ status: "failed", message: "The workstation did not answer in time." });
    expect(calls).toHaveLength(1);
    expect(calls[0].init?.signal?.aborted).toBe(true);
  });

  it("checks the same job again without posting another", async () => {
    const { calls } = fakeFetch([
      () => answer(200, { id: "job-9", state: "succeeded" }),
      () => answer(200, { dataset_id: "d", host: "api.coinbase.com", rows: 100 }),
    ]);

    await expect(checkPriceData("job-9", "api.coinbase.com")).resolves.toEqual({
      status: "stored",
      rows: 100,
      host: "api.coinbase.com",
    });
    expect(calls.map((c) => c.url)).toEqual(["/api/v1/jobs/job-9", "/api/v1/jobs/job-9/dataset"]);
    expect(calls.every((c) => c.init?.method === undefined)).toBe(true);
  });

  it("offers a load only for a venue and timeframe the fetch serves", () => {
    expect(canLoadPriceData({ venue: "kraken", pair: "SOLUSD" }, "1h")).toBe(true);
    expect(canLoadPriceData({ venue: "coinbase", pair: "SOL-USD" }, "1d")).toBe(true);
    expect(canLoadPriceData({ venue: "bybit", pair: "SOLUSDT" }, "1h")).toBe(false);
    expect(canLoadPriceData({ venue: "kraken", pair: "SOLUSD" }, "15m")).toBe(false);
  });
});
