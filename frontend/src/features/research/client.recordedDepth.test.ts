/**
 * Reading one bar's recorded depth check (M-03b): the route, its refusals,
 * and a body that is shown only when it is the check asked for and its
 * amounts follow exactly from the order at the run's fee rate. A stubbed
 * fetch; synthetic amounts, never market data.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readRecordedDepth } from "./client";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const JOB = "job-depth";
const OPEN = 10800000;

const fill = {
  status: "partial",
  requested: "99.60129601",
  filled: "2.00000000",
  remaining: "97.60129601",
  unfilled_because: "end_of_recorded_depth",
  fee: "0.2005",
  notional: "200.5",
  legs: [
    { price: "100", quantity: "1.5", fee: "0.15" },
    { price: "101", quantity: "0.5", fee: "0.0505" },
  ],
};

const served = {
  schema_version: "1",
  job_id: JOB,
  bar_ts: OPEN,
  venue: "kraken",
  pair: "SUIUSD",
  run_id: "a1".repeat(32),
  receipt_canonical_sha256: "b2".repeat(32),
  fee_bps: 10,
  order: { side: "buy", quantity: "99.60129601", price: "100.3000" },
  stop_excluded: true,
  fill_model: { id: "depth_constrained", version: 1 },
  status: "compared",
  reason: null,
  book: { sequence: 7, observed_ms: OPEN - 500, age_ms: 500, truncated: false, book_sha256: "c3".repeat(32) },
  fill,
  unused: "0",
};

const unknown = { ...served, status: "unknown", reason: "gap", book: null, fill: null, unused: null };
const stale = {
  ...unknown,
  reason: "stale",
  book: { sequence: 4, observed_ms: OPEN - 15001, age_ms: 15001 },
};

function stub(status: number, payload: unknown) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
    new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Reading a recorded depth check", () => {
  it("reads the bar's route with the session's cookie and keeps every digit served", async () => {
    const fetchMock = stub(200, served);
    const answer = await createHttpClient().getRecordedDepth!(JOB, OPEN);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/v1/jobs/${JOB}/recorded-depth/${OPEN}`);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(Object.keys(init.headers as Record<string, string>)).toContain("X-Krellbot-CSRF");
    expect(answer).toEqual({
      status: "loaded",
      depth: {
        job_id: JOB,
        bar_ts: OPEN,
        venue: "kraken",
        pair: "SUIUSD",
        fee_bps: 10,
        run_id: "a1".repeat(32),
        receipt_canonical_sha256: "b2".repeat(32),
        order: { side: "buy", quantity: "99.60129601", price: "100.3000" },
        stop_excluded: true,
        status: "compared",
        reason: null,
        book: { sequence: 7, observed_ms: OPEN - 500, age_ms: 500, truncated: false, book_sha256: "c3".repeat(32) },
        fill,
        unused: "0",
      },
    });
  });

  it.each([
    [409, { code: "depth_comparison_unavailable", reason: "holdout" }, { status: "refused", reason: "holdout" }],
    [409, { code: "comparison_unavailable", reason: "holdout" }, { status: "unreadable" }],
    [404, { code: "not_found", message: "job not found" }, { status: "missing" }],
    [200, { ...served, bar_ts: OPEN + 1 }, { status: "unreadable" }],
  ])("maps a %s answer", async (code, payload, expected) => {
    stub(code, payload);
    expect(await createHttpClient().getRecordedDepth!(JOB, OPEN)).toEqual(expected);
  });

  it("throws for a server error", async () => {
    stub(500, {});
    await expect(createHttpClient().getRecordedDepth!(JOB, OPEN)).rejects.toThrow("request failed: 500");
  });

  it("gives up on a check that never answers after the short reads' 10 seconds, and on one no longer wanted", async () => {
    vi.useFakeTimers();
    const signals: AbortSignal[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init?: RequestInit) => {
        if (init?.signal) signals.push(init.signal);
        return new Promise<Response>(() => {});
      }),
    );
    const outcome: { error?: unknown } = {};
    createHttpClient()
      .getRecordedDepth!(JOB, OPEN)
      .catch((error: unknown) => {
        outcome.error = error;
      });
    await vi.advanceTimersByTimeAsync(9_999);
    expect(outcome.error).toBeUndefined();
    await vi.advanceTimersByTimeAsync(1);
    expect((outcome.error as Error).message).toBe("read timed out after 10000ms");
    expect(signals[0].aborted).toBe(true);

    const leaving = new AbortController();
    void createHttpClient().getRecordedDepth!(JOB, OPEN, leaving.signal).catch(() => undefined);
    leaving.abort();
    expect(signals[1].aborted).toBe(true);
  });

  it("reads an unknown outcome with its reason, and the too-old book only when it was too old", () => {
    expect(readRecordedDepth(unknown, JOB, OPEN)).toMatchObject({ status: "unknown", reason: "gap", book: null });
    expect(readRecordedDepth(stale, JOB, OPEN)?.book).toEqual({
      sequence: 4,
      observed_ms: OPEN - 15001,
      age_ms: 15001,
      truncated: null,
      book_sha256: null,
    });
    expect(readRecordedDepth({ ...stale, book: { sequence: 4, observed_ms: OPEN - 15000, age_ms: 15000 } }, JOB, OPEN)).toBeNull();
  });

  it("reads nothing it cannot check, and nothing whose amounts do not add up exactly", () => {
    const legs = fill.legs;
    for (const broken of [
      { ...served, job_id: "job-other" },
      { ...served, fee_bps: 10.5 },
      { ...served, run_id: "A1".repeat(32) },
      { ...served, order: { ...served.order, quantity: 99.60129601 } },
      { ...served, order: { ...served.order, side: "short" } },
      { ...served, stop_excluded: "yes" },
      { ...served, status: "filled" },
      { ...served, reason: "gap" },
      // The book used must be at most 15 s old and name its own time and age at this open.
      { ...served, book: { ...served.book, age_ms: 15001, observed_ms: OPEN - 15001 } },
      { ...served, book: { ...served.book, observed_ms: OPEN - 400 } },
      { ...served, book: { ...served.book, truncated: undefined } },
      // Every part adds up: the request is the order, the parts the request, the levels the fill.
      { ...served, fill: { ...fill, requested: "99.60129602", remaining: "97.60129602" } },
      { ...served, fill: { ...fill, remaining: "97.60129600" } },
      { ...served, fill: { ...fill, filled: "2.1", remaining: "97.50129601" } },
      { ...served, fill: { ...fill, fee: "0.2006" } },
      { ...served, fill: { ...fill, notional: "200.4" } },
      { ...served, fill: { ...fill, legs: [legs[0], { ...legs[1], fee: "0.05" }] } },
      // Each level pays the run's rate on its own, even when the total fee would still match.
      { ...served, fill: { ...fill, legs: [{ ...legs[0], fee: "0.1505" }, { ...legs[1], fee: "0.05" }] } },
      { ...served, fill: { ...fill, legs: [legs[1], legs[0]] } },
      { ...served, fill: { ...fill, status: "filled" } },
      { ...served, fill: { ...fill, unfilled_because: null } },
      { ...served, fill: { ...fill, unfilled_because: "limit_price" } },
      { ...served, fill: { ...fill, notional: "2.005e2" } },
      { ...served, unused: "-1" },
      { ...unknown, fill },
      { ...unknown, unused: "0" },
      { ...unknown, book: served.book },
      { ...stale, book: null },
      { ...unknown, reason: "" },
    ]) {
      expect(readRecordedDepth(broken, JOB, OPEN)).toBeNull();
    }
    expect(readRecordedDepth(served, JOB, OPEN + 3600000)).toBeNull();
    expect(readRecordedDepth(served, JOB, OPEN)).not.toBeNull();
  });
});
