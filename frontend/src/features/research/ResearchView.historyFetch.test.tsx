import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

/**
 * Fetch public candle history from the Research view (decision 19): a small
 * form that starts a `data.fetch_history` job, says plainly which public host
 * the request goes to, and, once the job stores the closed candles, offers
 * the stored dataset as the research data.
 *
 * Transport note: `fetch` is stubbed per test; every candle stamp and count
 * below is a synthetic fixture, never market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

// 2026-11-01T00:00:00Z and 2026-11-02T00:00:00Z.
const DAY_1 = 1_793_491_200_000;
const DAY_MS = 86_400_000;
const DATASET_ID = `kraken__XBTUSD__1h__${"a".repeat(64)}`;
const DATASET_CSV = `/home/synthetic/.krellbot/datasets/imported/kraken__XBTUSD__1h/${"a".repeat(64)}.csv`;

function makeClient(): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-r", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(null),
    getJob: vi.fn().mockResolvedValue(null),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
  };
}

type Route = { status: number; body: unknown };

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** A fetch stub answering by method and path; every call is recorded. */
function stubFetch(routes: Record<string, Route | Route[]>) {
  const calls: Array<{ method: string; path: string; body: unknown; headers: Record<string, string> }> = [];
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = (init?.headers ?? {}) as Record<string, string>;
    calls.push({
      method,
      path,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : null,
      headers,
    });
    const route = routes[`${method} ${path}`];
    if (route === undefined) {
      return json(404, { code: "not_found" });
    }
    const next = Array.isArray(route) ? (route.length > 1 ? route.shift()! : route[0]) : route;
    return json(next.status, next.body);
  });
  vi.stubGlobal("fetch", mock);
  return { mock, calls };
}

function panel(): HTMLElement {
  return screen.getByTestId("research-history-fetch");
}

function fillForm(options: { venue?: string; pair?: string; first?: string; last?: string } = {}): void {
  const scope = within(panel());
  if (options.venue !== undefined) {
    fireEvent.change(scope.getByLabelText("Exchange"), { target: { value: options.venue } });
  }
  fireEvent.change(scope.getByLabelText("Market symbol"), { target: { value: options.pair ?? "xbtusd" } });
  fireEvent.change(scope.getByLabelText("First day (UTC)"), { target: { value: options.first ?? "2026-11-01" } });
  fireEvent.change(scope.getByLabelText("Last day (UTC)"), { target: { value: options.last ?? "2026-11-02" } });
}

function openPanel(): void {
  fireEvent.click(within(panel()).getByRole("button", { name: /fetch public candles/i }));
}

const JOB = {
  schema_version: "1",
  id: "fetch-1",
  kind: "data.fetch_history",
  state: "running",
  created_at: null,
  started_at: null,
  finished_at: null,
  progress: null,
  result_ref: null,
  error: null,
  correlation_id: "research-history",
};

const COVERAGE = {
  schema_version: "1",
  job_id: "fetch-1",
  coverage: {
    label: "complete",
    source_kind: "content-addressed cache kraken/XBTUSD/1h",
    tf: "1h",
    first_bar_ms: DAY_1,
    last_bar_ms: DAY_1 + 47 * 3_600_000,
    bar_count: 48,
    expected_bars: 48,
    missing_count: 0,
    missing_first: [],
    off_grid_count: 0,
    duplicate_count: 0,
    dropped_rows: 0,
  },
};

const DATASET = {
  schema_version: "1",
  job_id: "fetch-1",
  dataset_id: DATASET_ID,
  dataset_csv: DATASET_CSV,
  venue: "kraken",
  pair: "XBTUSD",
  timeframe: "1h",
  host: "api.kraken.com",
  rows: 48,
  data_manifest_sha256: "a".repeat(64),
};

describe("Research: fetch public candle history", () => {
  it("names the public host the request goes to, and asks nothing until Fetch is pressed", () => {
    const { mock } = stubFetch({});
    render(<ResearchView client={makeClient()} />);
    const host = within(panel()).getByTestId("research-history-host");
    expect(host.textContent).toBe(
      "Fetch asks api.kraken.com for public Kraken candles. Kraken serves only its latest 720 bars. " +
        "No keys or account details are sent.",
    );
    fireEvent.change(within(panel()).getByLabelText("Exchange"), { target: { value: "coinbase" } });
    expect(host.textContent).toBe(
      "Fetch asks api.coinbase.com for public Coinbase candles. Coinbase is asked for at most 300 bars a request. " +
        "No keys or account details are sent.",
    );
    // The two venues the tick already fetches and research accepts; nothing else.
    const options = within(panel()).getAllByRole("option", { hidden: true }).map((o) => o.getAttribute("value"));
    expect(options.filter((v) => v === "kraken" || v === "coinbase")).toEqual(["kraken", "coinbase"]);
    expect(options).not.toContain("binance");
    expect(mock).not.toHaveBeenCalled();
  });

  it("starts the job, waits for it, and offers the stored dataset as the research data", async () => {
    const { calls } = stubFetch({
      "POST /api/v1/data/jobs": { status: 200, body: JOB },
      "GET /api/v1/jobs/fetch-1": [
        { status: 200, body: JOB },
        { status: 200, body: { ...JOB, state: "succeeded", result_ref: DATASET_ID } },
      ],
      "GET /api/v1/jobs/fetch-1/dataset": { status: 200, body: DATASET },
      "GET /api/v1/jobs/fetch-1/coverage": { status: 200, body: COVERAGE },
    });
    render(<ResearchView client={makeClient()} />);
    openPanel();
    fillForm();
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));

    const stored = await within(panel()).findByTestId("research-history-stored", {}, { timeout: 3000 });
    expect(stored.textContent).toBe("Stored 48 closed bars from api.kraken.com.");
    expect(within(panel()).getByTestId("research-history-dataset-id").textContent).toBe(DATASET_ID);
    expect(within(panel()).getByTestId("research-history-coverage").textContent).toBe(
      "Complete: 48 of 48 expected bars · content-addressed cache kraken/XBTUSD/1h",
    );

    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe("/api/v1/data/jobs");
    expect(post?.body).toEqual({
      kind: "data.fetch_history",
      correlation_id: "research-history",
      venue: "kraken",
      pair: "XBTUSD",
      timeframe: "1h",
      from_ms: DAY_1,
      to_ms: DAY_1 + 2 * DAY_MS - 1,
    });
    expect(Object.keys(post?.headers ?? {})).toContain("X-Krellbot-CSRF");

    fireEvent.click(within(panel()).getByRole("button", { name: "Use as research data" }));
    expect((screen.getByLabelText(/dataset path/i) as HTMLInputElement).value).toBe(DATASET_CSV);
  });

  it("shows a refused request in the server's words, with the raw code under a closed Details", async () => {
    const { calls } = stubFetch({
      "POST /api/v1/data/jobs": {
        status: 400,
        body: {
          schema_version: "1",
          code: "history_window_out_of_reach",
          message: "Kraken's public endpoint serves only its latest 720 bars, so this window starts too early.",
        },
      },
    });
    render(<ResearchView client={makeClient()} />);
    openPanel();
    fillForm();
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));
    const alert = await within(panel()).findByRole("alert");
    expect(alert.textContent).toBe(
      "Kraken's public endpoint serves only its latest 720 bars, so this window starts too early.",
    );
    const details = within(panel()).getByTestId("research-history-error-code") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("history_window_out_of_reach");
    expect(calls.filter((c) => c.method === "GET")).toEqual([]);
  });

  it("shows a failed job's typed error and stores nothing on screen", async () => {
    stubFetch({
      "POST /api/v1/data/jobs": { status: 200, body: JOB },
      "GET /api/v1/jobs/fetch-1": {
        status: 200,
        body: {
          ...JOB,
          state: "failed",
          error: {
            code: "history_host_unreachable",
            message: "api.kraken.com could not be reached. Nothing was stored.",
          },
        },
      },
    });
    render(<ResearchView client={makeClient()} />);
    openPanel();
    fillForm();
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));
    const alert = await within(panel()).findByRole("alert", {}, { timeout: 3000 });
    expect(alert.textContent).toBe("api.kraken.com could not be reached. Nothing was stored.");
    expect(within(panel()).getByTestId("research-history-error-code").textContent).toContain(
      "history_host_unreachable",
    );
    expect(within(panel()).queryByTestId("research-history-stored")).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Use as research data" })).toBeNull();
  });

  it("refuses an incomplete form on the page without asking the workstation", () => {
    const { mock } = stubFetch({});
    render(<ResearchView client={makeClient()} />);
    openPanel();
    fillForm({ pair: "   " });
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));
    expect(within(panel()).getByRole("alert").textContent).toBe("Enter the market symbol, like XBTUSD.");
    fillForm({ first: "2026-11-03", last: "2026-11-02" });
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));
    expect(within(panel()).getByRole("alert").textContent).toBe(
      "Pick a first and a last day, the first on or before the last.",
    );
    expect(mock).not.toHaveBeenCalled();
  });

  it("cancels a running fetch through the job's cancel route", async () => {
    const { calls } = stubFetch({
      "POST /api/v1/data/jobs": { status: 200, body: JOB },
      "GET /api/v1/jobs/fetch-1": [
        { status: 200, body: JOB },
        { status: 200, body: JOB },
        { status: 200, body: { ...JOB, state: "cancelled" } },
      ],
      "POST /api/v1/jobs/fetch-1/cancel": { status: 200, body: { ...JOB, state: "cancelling" } },
    });
    render(<ResearchView client={makeClient()} />);
    openPanel();
    fillForm({ venue: "coinbase", pair: "btc-usd" });
    fireEvent.click(within(panel()).getByRole("button", { name: "Fetch candles" }));
    const cancel = await within(panel()).findByRole("button", { name: "Cancel fetch" });
    fireEvent.click(cancel);
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/jobs/fetch-1/cancel")).toBe(true));
    const status = await within(panel()).findByTestId("research-history-cancelled", {}, { timeout: 3000 });
    expect(status.textContent).toBe("Fetch cancelled. Nothing was added to your datasets.");
    const post = calls.find((c) => c.path === "/api/v1/data/jobs");
    expect(post?.body).toMatchObject({ venue: "coinbase", pair: "BTC-USD" });
  });
});
