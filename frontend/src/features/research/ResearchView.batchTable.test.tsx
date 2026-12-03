import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  createHttpClient,
  readResearchBatch,
  readResearchCoverage,
  researchCoverageLine,
  type ResearchBatch,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Batch research over fixed dates (F21): one strategy over up to eight fixed
 * windows, every member recorded. Research shows one row per member with
 * the single result's own cells for total return, max drawdown, trade count
 * and buy-and-hold return (M28.10), the member's coverage line (M29.2) and
 * its run id (M29.1), labelled simulated from the engine's own labels.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. Every
 * receipt, stamp and count below is a synthetic backtest fixture, never
 * market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

// 2026-03-02T00:00:00Z and the hours after it: synthetic bar-open stamps.
const T0 = 1_772_409_600_000;
const HOUR_MS = 3_600_000;
const RUN_A = "a".repeat(64);
const RUN_B = "b".repeat(64);

const receiptA = {
  engine_version: "0.9.7",
  pack_sha256: "abc",
  data_manifest_sha256: "feedface",
  venue: "kraken",
  pair: "SUIUSD",
  tf: "1h",
  from: "2026-03-02",
  to: "2026-03-03",
  fee_bps: 10,
  slippage_bps: 20,
  slippage_mult: 1.0,
  metrics: {
    total_return_pct: 12.345,
    cagr_pct: null,
    max_drawdown_pct: -3.205,
    return_to_dd: 3.85,
    per_year: { "2026": 12.345 },
    trade_count: 4,
    exposure_pct: 40,
    buy_and_hold: {
      total_return_pct: 5.125,
      cagr_pct: null,
      max_drawdown_pct: -8,
      return_to_dd: 0.64,
      per_year: { "2026": 5.125 },
      trade_count: 1,
      exposure_pct: 100,
    },
  },
  equity_curve: [0, 12.345],
};

const receiptB = {
  ...receiptA,
  from: "2026-03-04",
  to: "2026-03-05",
  metrics: {
    ...receiptA.metrics,
    total_return_pct: -1.5,
    max_drawdown_pct: -2.25,
    trade_count: 1,
    buy_and_hold: { ...receiptA.metrics.buy_and_hold, total_return_pct: -0.75 },
  },
};

const completeCoverage = {
  schema_version: "1",
  label: "complete",
  source_kind: "user CSV — venue not verified",
  venue: "kraken",
  pair: "SUIUSD",
  tf: "1h",
  timestamp_semantic: "bar_open",
  data_manifest_sha256: "feedface",
  window_sha256: "c".repeat(64),
  first_bar_ms: T0,
  last_bar_ms: T0 + 23 * HOUR_MS,
  bar_count: 24,
  expected_bars: 24,
  missing_count: 0,
  missing_first: [],
  off_grid_count: 0,
  duplicate_count: 0,
  dropped_rows: 0,
};

const gappyCoverage = {
  ...completeCoverage,
  label: "incomplete",
  first_bar_ms: T0 + 24 * HOUR_MS,
  last_bar_ms: T0 + 33 * HOUR_MS,
  bar_count: 9,
  expected_bars: 10,
  missing_count: 1,
  missing_first: [T0 + 27 * HOUR_MS],
};

type WireMember = Record<string, unknown>;

function wireMember(index: number, overrides: WireMember): WireMember {
  return {
    index,
    dataset_id: null,
    venue: "kraken",
    pair: "SUIUSD",
    timeframe: "1h",
    from_ms: T0 + index * 24 * HOUR_MS,
    to_ms: T0 + (index * 24 + 23) * HOUR_MS,
    status: "not_run",
    code: null,
    message: null,
    receipt: null,
    run: null,
    coverage: null,
    ...overrides,
  };
}

function wireBatch(state: string, members: WireMember[], labels: string[] = ["simulated"]): unknown {
  return {
    schema_version: "1",
    job_id: "batch-1",
    state,
    batch: {
      schema_version: "1",
      job_id: "batch-1",
      basis: "backtest",
      labels,
      member_count: members.length,
      members,
    },
  };
}

const finishedWire = wireBatch("succeeded", [
  wireMember(0, {
    status: "ok",
    receipt: receiptA,
    run: { run_id: RUN_A, state: "succeeded" },
    coverage: completeCoverage,
  }),
  wireMember(1, {
    status: "refused",
    code: "gapped_data",
    message: "The data for this window has gaps.",
    run: { run_id: null, state: "failed" },
    coverage: gappyCoverage,
  }),
  wireMember(2, { status: "not_run" }),
]);

function batchOf(wire: unknown): ResearchBatch {
  const batch = readResearchBatch(wire);
  if (batch === null) {
    throw new Error("fixture batch did not read");
  }
  return batch;
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  const stored: StoredResult = { legacy_receipt: receiptA, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-single", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "batch-1", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitBatch: vi.fn().mockResolvedValue({ id: "batch-1", state: "running" }),
    getBatch: vi.fn().mockResolvedValue(batchOf(finishedWire)),
    ...overrides,
  };
}

function setField(label: RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

/** Fill the setup's dataset path and window, then add it to the batch. */
function addWindow(dataset: string, from: number, to: number): void {
  setField(/dataset path/i, dataset);
  setField(/^from$/i, String(from));
  setField(/^to$/i, String(to));
  fireEvent.click(screen.getByRole("button", { name: "Add this window" }));
}

async function renderWithMarket(client: ResearchClient): Promise<HTMLElement> {
  render(<ResearchView client={client} revisionId="rev-batch" />);
  const panel = screen.getByTestId("research-batch");
  // The strategy's own market fills the member's venue and pair.
  await waitFor(() => {
    expect((within(panel).getByLabelText("Pair") as HTMLInputElement).value).toBe("SUIUSD");
  });
  expect((within(panel).getByLabelText("Venue") as HTMLSelectElement).value).toBe("kraken");
  return panel;
}

async function runBatchAndShowTable(client: ResearchClient): Promise<HTMLElement> {
  const panel = await renderWithMarket(client);
  setField(/^timeframe$/i, "1h");
  setField(/fee basis points/i, "10");
  addWindow("fixtures/synthetic.csv", T0, T0 + 23 * HOUR_MS);
  fireEvent.click(within(panel).getByTestId("research-batch-run"));
  return await screen.findByTestId("research-batch-table");
}

function row(table: HTMLElement, index: number): HTMLElement {
  return within(table).getByTestId(`research-batch-member-${index}`);
}

function cell(table: HTMLElement, index: number, key: string): HTMLElement {
  return within(row(table, index)).getByTestId(`research-batch-member-${index}-${key}`);
}

describe("Research batch table: one row per member", () => {
  it("adds fixed windows from the setup and submits them as one batch", async () => {
    const client = makeClient();
    const panel = await renderWithMarket(client);
    setField(/^timeframe$/i, "1h");
    setField(/fee basis points/i, "10");
    setField(/slippage basis points/i, "20");
    addWindow("fixtures/a.csv", T0, T0 + 23 * HOUR_MS);
    addWindow("fixtures/b.csv", T0 + 24 * HOUR_MS, T0 + 47 * HOUR_MS);

    const draft = within(panel).getByTestId("research-batch-draft");
    expect(within(draft).getAllByRole("listitem")).toHaveLength(2);
    expect(within(panel).getByTestId("research-batch-draft-1").textContent).toContain("fixtures/b.csv");
    // A window can be taken out again before the run.
    addWindow("fixtures/c.csv", T0, T0);
    fireEvent.click(within(panel).getByRole("button", { name: "Remove window 3" }));
    expect(within(draft).getAllByRole("listitem")).toHaveLength(2);

    fireEvent.click(within(panel).getByRole("button", { name: /^Run batch \(2 of 8 windows\)$/ }));
    await screen.findByTestId("research-batch-table");
    expect(client.submitBatch).toHaveBeenCalledTimes(1);
    expect(client.submitBatch).toHaveBeenCalledWith({
      feeBps: 10,
      slippageBps: 20,
      revisionId: "rev-batch",
      members: [
        { datasetPath: "fixtures/a.csv", fromMs: T0, toMs: T0 + 23 * HOUR_MS, venue: "kraken", pair: "SUIUSD", timeframe: "1h" },
        {
          datasetPath: "fixtures/b.csv",
          fromMs: T0 + 24 * HOUR_MS,
          toMs: T0 + 47 * HOUR_MS,
          venue: "kraken",
          pair: "SUIUSD",
          timeframe: "1h",
        },
      ],
    });
    // A batch is its own job: the single run was never submitted.
    expect(client.submitRun).not.toHaveBeenCalled();
    expect(client.getBatch).toHaveBeenCalledWith("batch-1");
    expect(within(panel).getByTestId("research-batch-job-id").textContent).toBe("batch job batch-1");
  });

  it("shows every member: its receipt's cells, its coverage line and its run id", async () => {
    const table = await runBatchAndShowTable(makeClient());
    expect(table.querySelectorAll("tbody tr")).toHaveLength(3);

    // The scored member, through the single result's own cells.
    expect(cell(table, 0, "result").textContent).toBe("Scored");
    expect(cell(table, 0, "total-return-pct").textContent).toBe("12.34");
    expect(cell(table, 0, "total-return-pct").getAttribute("title")).toBe("12.345");
    expect(cell(table, 0, "max-drawdown").textContent).toBe("-3.20%");
    expect(cell(table, 0, "max-drawdown").getAttribute("title")).toBe("-3.205%");
    expect(cell(table, 0, "trade-count").textContent).toBe("4");
    expect(cell(table, 0, "buy-and-hold-return-pct").textContent).toBe("5.12");
    expect(cell(table, 0, "coverage").textContent).toBe(
      "Complete: 24 of 24 expected bars · user CSV — venue not verified",
    );
    expect(cell(table, 0, "run-id").textContent).toBe(RUN_A);

    // The refused member keeps its code, its words and its window's coverage.
    expect(cell(table, 1, "result").textContent).toBe(
      "Refused (gapped_data): The data for this window has gaps.",
    );
    for (const key of ["total-return-pct", "max-drawdown", "trade-count", "buy-and-hold-return-pct"]) {
      expect(cell(table, 1, key).textContent).toBe("unavailable");
      expect(cell(table, 2, key).textContent).toBe("unavailable");
    }
    const missing = plainTime(T0 + 27 * HOUR_MS);
    expect(cell(table, 1, "coverage").textContent).toBe(
      `Incomplete: 9 of 10 expected bars · 1 missing, first ${missing.text} · user CSV — venue not verified`,
    );
    expect(cell(table, 1, "coverage").getAttribute("title")).toBe(`First missing bars (UTC): ${missing.iso}`);
    expect(cell(table, 1, "run-id").textContent).toBe("unavailable");

    // The member never reached reads not run, never a number.
    expect(cell(table, 2, "result").textContent).toBe("Not run");
    expect(cell(table, 2, "coverage").textContent).toBe("unavailable");
    expect(cell(table, 2, "run-id").textContent).toBe("unavailable");

    // Each row names its market and its fixed window in plain time, the exact stamp kept.
    const window = cell(table, 1, "window");
    expect(window.textContent).toContain("2. kraken SUIUSD 1h");
    const stamps = Array.from(window.querySelectorAll("time"), (t) => t.getAttribute("datetime"));
    expect(stamps).toEqual([plainTime(T0 + 24 * HOUR_MS).iso, plainTime(T0 + 47 * HOUR_MS).iso]);

    expect(screen.getByTestId("research-batch-summary").textContent).toBe(
      "Batch finished: 1 of 3 scored, 1 refused, 1 not run.",
    );
  });

  it("reads each cell exactly as the single result panel reads the same receipt", async () => {
    const client = makeClient();
    const table = await runBatchAndShowTable(client);

    // The single run on the same receipt, through the M28.10 result panel.
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
    const result = await screen.findByTestId("research-result");
    const pairs: Array<[string, string]> = [
      ["total-return-pct", "research-result-total-return-pct"],
      ["max-drawdown", "research-result-max-drawdown"],
      ["trade-count", "research-result-trade-count"],
      ["buy-and-hold-return-pct", "research-result-buy-and-hold-return-pct"],
    ];
    for (const [key, testId] of pairs) {
      const single = within(result).getByTestId(testId);
      expect(cell(table, 0, key).textContent).toBe(single.textContent);
      expect(cell(table, 0, key).getAttribute("title")).toBe(single.getAttribute("title"));
    }
    // The columns carry the result panel's own labels.
    const headers = Array.from(table.querySelectorAll("thead th"), (th) => th.textContent);
    expect(headers).toEqual([
      "Window",
      "Result",
      "Total return (%)",
      "Max drawdown",
      "Trade count",
      "Buy and hold return (%)",
      "Data coverage",
      "Run id",
    ]);
  });

  it("labels the batch simulated from the engine's labels only", async () => {
    await runBatchAndShowTable(makeClient());
    const labels = screen.getAllByTestId("research-batch-label");
    expect(labels.map((label) => label.textContent)).toEqual(["Simulated"]);
    expect(screen.getByTestId("research-batch-honesty").textContent).toBe(
      "Backtest / pinned fixture — not live market performance.",
    );
    cleanup();

    // No label from the engine, no pill; an unknown one is never shown.
    const unlabelled = wireBatch("succeeded", [
      wireMember(0, { status: "ok", receipt: receiptA, run: { run_id: RUN_A }, coverage: completeCoverage }),
    ], ["made-up"]);
    await runBatchAndShowTable(makeClient({ getBatch: vi.fn().mockResolvedValue(batchOf(unlabelled)) }));
    expect(screen.queryAllByTestId("research-batch-label")).toHaveLength(0);
    expect(screen.getByTestId("research-batch-honesty")).toBeDefined();
  });

  it("follows the batch's progress, cancels between members and keeps the members done", async () => {
    // The member in flight when the cancel came keeps no result (code "cancelled").
    const cancelled = wireBatch("cancelled", [
      wireMember(0, { status: "ok", receipt: receiptB, run: { run_id: RUN_B }, coverage: completeCoverage }),
      wireMember(1, {
        status: "refused",
        code: "cancelled",
        message: "The batch was cancelled before this member's result was kept.",
        run: { run_id: RUN_A, state: "cancelled" },
        coverage: completeCoverage,
      }),
      wireMember(2, { status: "not_run" }),
    ]);
    let cancelRequested = false;
    const client = makeClient({
      getJob: vi.fn().mockImplementation(async () =>
        cancelRequested
          ? { id: "batch-1", state: "cancelled" }
          : { id: "batch-1", state: "running", progress: { done: 1, total: 3, unit: "member" } },
      ),
      cancelJob: vi.fn().mockImplementation(async () => {
        cancelRequested = true;
      }),
      getBatch: vi.fn().mockResolvedValue(batchOf(cancelled)),
    });
    const panel = await renderWithMarket(client);
    setField(/^timeframe$/i, "1h");
    setField(/fee basis points/i, "10");
    addWindow("fixtures/synthetic.csv", T0, T0 + 23 * HOUR_MS);
    fireEvent.click(within(panel).getByTestId("research-batch-run"));

    await waitFor(() => {
      expect(screen.getByTestId("research-batch-status").textContent).toBe(
        "Running the batch: 1 of 3 windows done…",
      );
    });
    expect(client.getBatch).not.toHaveBeenCalled();
    fireEvent.click(within(panel).getByRole("button", { name: "Cancel batch" }));
    expect(client.cancelJob).toHaveBeenCalledWith("batch-1");

    const table = await screen.findByTestId("research-batch-table");
    expect(screen.getByTestId("research-batch-summary").textContent).toBe(
      "Batch cancelled: 1 of 3 scored, 0 refused, 1 cancelled, 1 not run.",
    );
    expect(cell(table, 0, "total-return-pct").textContent).toBe("-1.50");
    expect(cell(table, 0, "run-id").textContent).toBe(RUN_B);
    expect(cell(table, 1, "result").textContent).toBe(
      "Cancelled: The batch was cancelled before this member's result was kept.",
    );
    expect(cell(table, 1, "total-return-pct").textContent).toBe("unavailable");
    expect(cell(table, 1, "run-id").textContent).toBe(RUN_A);
    expect(cell(table, 2, "result").textContent).toBe("Not run");
    expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull();
  });

  it("keeps following a batch that runs past ten minutes, with Cancel on offer", async () => {
    let now = Date.now();
    const clock = vi.spyOn(Date, "now").mockImplementation(() => now);
    try {
      let reads = 0;
      const client = makeClient({
        getJob: vi.fn().mockImplementation(async () => {
          reads += 1;
          // Each read of the job lands four minutes after the one before.
          now += 4 * 60 * 1000;
          return reads < 5
            ? { id: "batch-1", state: "running", progress: { done: 1, total: 3, unit: "member" } }
            : { id: "batch-1", state: "succeeded" };
        }),
      });
      const panel = await renderWithMarket(client);
      setField(/^timeframe$/i, "1h");
      setField(/fee basis points/i, "10");
      addWindow("fixtures/synthetic.csv", T0, T0 + 23 * HOUR_MS);
      fireEvent.click(within(panel).getByTestId("research-batch-run"));

      // Sixteen minutes in, the batch is still followed and can still be cancelled.
      await waitFor(() => {
        expect(reads).toBeGreaterThanOrEqual(4);
      });
      expect(within(panel).getByRole("button", { name: "Cancel batch" })).toBeDefined();
      expect(screen.getByTestId("research-batch-status").textContent).toBe(
        "Running the batch: 1 of 3 windows done…",
      );
      // It is read once it ends, never given up on while it runs.
      await screen.findByTestId("research-batch-table");
      expect(screen.queryByTestId("research-batch-read-error")).toBeNull();
      expect(client.getBatch).toHaveBeenCalledWith("batch-1");
    } finally {
      clock.mockRestore();
    }
  });

  it("refuses a window the batch cannot run before anything is sent", async () => {
    const client = makeClient();
    const panel = await renderWithMarket(client);
    const error = (): string | null => within(panel).queryByTestId("research-batch-error")?.textContent ?? null;

    fireEvent.click(within(panel).getByTestId("research-batch-run"));
    expect(error()).toBe("Add at least one window to run a batch.");

    fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    expect(error()).toBe("Enter a dataset path above to add this window.");

    setField(/dataset path/i, "fixtures/synthetic.csv");
    setField(/^from$/i, "-1");
    setField(/^to$/i, String(T0));
    fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    expect(error()).toBe("From and To must be 0 or later for a batch window.");

    setField(/^from$/i, String(T0 + HOUR_MS));
    setField(/^to$/i, String(T0));
    fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    expect(error()).toBe("From must be less than or equal to To for the inclusive scored window");

    setField(/^to$/i, String(T0 + HOUR_MS));
    fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    expect(error()).toBe("Enter the window's timeframe, for example 1h.");

    setField(/^timeframe$/i, "1h");
    for (let n = 0; n < 8; n += 1) {
      fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    }
    expect(within(panel).getAllByRole("listitem")).toHaveLength(8);
    fireEvent.click(within(panel).getByRole("button", { name: "Add this window" }));
    expect(error()).toBe("A batch holds at most 8 windows.");

    fireEvent.change(within(panel).getByLabelText("Venue"), { target: { value: "" } });
    fireEvent.click(within(panel).getByTestId("research-batch-run"));
    // The fee is still blank: nothing is sent.
    expect(error()).toBe("Fee basis points must be a nonnegative integer");
    expect(client.submitBatch).not.toHaveBeenCalled();
  });

  it("runs the typed pack path when no revision is open, and sends nothing without a strategy", async () => {
    const client = makeClient();
    render(<ResearchView client={client} />);
    const panel = screen.getByTestId("research-batch");
    const error = (): string | null => within(panel).queryByTestId("research-batch-error")?.textContent ?? null;
    fireEvent.change(within(panel).getByLabelText("Venue"), { target: { value: "coinbase" } });
    fireEvent.change(within(panel).getByLabelText("Pair"), { target: { value: "BTCUSD" } });
    setField(/^timeframe$/i, "4h");
    setField(/fee basis points/i, "10");
    addWindow("fixtures/a.csv", T0, T0 + 4 * HOUR_MS);

    fireEvent.click(within(panel).getByTestId("research-batch-run"));
    expect(error()).toBe("Enter a pack path above, or open a saved revision, to run a batch.");
    expect(client.submitBatch).not.toHaveBeenCalled();

    setField(/pack path/i, "packs/local.json");
    fireEvent.click(within(panel).getByTestId("research-batch-run"));
    await screen.findByTestId("research-batch-table");
    expect(client.submitBatch).toHaveBeenCalledWith({
      feeBps: 10,
      packPath: "packs/local.json",
      members: [
        { datasetPath: "fixtures/a.csv", fromMs: T0, toMs: T0 + 4 * HOUR_MS, venue: "coinbase", pair: "BTCUSD", timeframe: "4h" },
      ],
    });
  });

  it("names each value's column for the phone layout and keeps the table's roles", async () => {
    const table = await runBatchAndShowTable(makeClient());
    // A header row and one row per member, each led by its window.
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).getAllByRole("rowheader")).toHaveLength(3);
    expect(within(table).getAllByRole("columnheader")).toHaveLength(8);
    for (const index of [0, 1, 2]) {
      const labels = Array.from(row(table, index).querySelectorAll("td"), (td) => td.getAttribute("data-label"));
      expect(labels).toEqual([
        "Result",
        "Total return (%)",
        "Max drawdown",
        "Trade count",
        "Buy and hold return (%)",
        "Data coverage",
        "Run id",
      ]);
    }
  });

  it("appears only for a client that can run a batch", () => {
    const { submitBatch: _s, getBatch: _g, ...single } = makeClient();
    render(<ResearchView client={single} />);
    expect(screen.queryByTestId("research-batch")).toBeNull();
  });
});

describe("Research batch client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }

  it("posts one research.batch with each member's exact window, and reads the batch back unchanged", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const responses = [jsonResponse({ id: "batch-1", state: "running" }), jsonResponse(finishedWire)];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push({ url, init });
        return responses.shift() as Response;
      }),
    );
    const client = createHttpClient();
    const summary = await client.submitBatch?.({
      feeBps: 10,
      packPath: "packs/local.json",
      holdoutFromMs: T0 + 48 * HOUR_MS,
      holdoutToMs: T0 + 50 * HOUR_MS,
      members: [
        { datasetPath: "fixtures/a.csv", fromMs: T0, toMs: 9_007_199_254_740_991, venue: "kraken", pair: "SUIUSD", timeframe: "1h" },
      ],
    });
    expect(summary).toEqual({ id: "batch-1", state: "running" });
    expect(calls[0].url).toBe("/api/v1/research/jobs");
    expect(calls[0].init.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      kind: "research.batch",
      correlation_id: "research-ui",
      fee_bps: 10,
      pack_path: "packs/local.json",
      holdout_from_ms: T0 + 48 * HOUR_MS,
      holdout_to_ms: T0 + 50 * HOUR_MS,
      members: [
        { dataset_csv: "fixtures/a.csv", from_ms: T0, to_ms: 9_007_199_254_740_991, venue: "kraken", pair: "SUIUSD", timeframe: "1h" },
      ],
    });

    const batch = await client.getBatch?.("batch 1");
    expect(calls[1].url).toBe("/api/v1/jobs/batch%201/batch");
    expect(batch?.state).toBe("succeeded");
    expect(batch?.labels).toEqual(["simulated"]);
    // The receipt is passed through exactly as the engine stored it.
    expect(batch?.members[0].receipt).toEqual(receiptA);
    expect(batch?.members[0].run_id).toBe(RUN_A);
    expect(batch?.members[0].coverage).toEqual(readResearchCoverage({ coverage: completeCoverage }));
    const refusedCoverage = batch?.members[1].coverage ?? null;
    if (refusedCoverage === null) {
      throw new Error("the refused member's coverage did not read");
    }
    expect(researchCoverageLine(refusedCoverage)).toContain("Incomplete");
  });

  it("reads a batch it cannot trust as unavailable, never a guessed row", () => {
    const ok = { status: "ok", receipt: receiptA, run: { run_id: RUN_A }, coverage: completeCoverage };
    expect(readResearchBatch(finishedWire)).not.toBeNull();
    // A scored member with no receipt, an unknown status, members out of order, none at all.
    expect(readResearchBatch(wireBatch("succeeded", [wireMember(0, { status: "ok" })]))).toBeNull();
    expect(readResearchBatch(wireBatch("succeeded", [wireMember(0, { status: "done" })]))).toBeNull();
    expect(readResearchBatch(wireBatch("succeeded", [wireMember(1, ok)]))).toBeNull();
    expect(readResearchBatch(wireBatch("succeeded", []))).toBeNull();
    expect(readResearchBatch(wireBatch("succeeded", Array.from({ length: 9 }, (_, i) => wireMember(i, {}))))).toBeNull();
    expect(readResearchBatch({ state: "succeeded" })).toBeNull();
    // A run id that is not a sha256, or a coverage that does not add up, reads unavailable on its row.
    const odd = readResearchBatch(
      wireBatch("succeeded", [wireMember(0, { ...ok, run: { run_id: "not-a-sha" }, coverage: { label: "complete" } })]),
    );
    expect(odd?.members[0].run_id).toBeNull();
    expect(odd?.members[0].coverage).toBeNull();
  });

  it("reads a job's progress when it reports one", async () => {
    const responses = [
      jsonResponse({ id: "batch-1", state: "running", progress: { done: 2, total: 3, unit: "member" } }),
      jsonResponse({ id: "batch-1", state: "running", progress: { done: 4, total: 3, unit: "member" } }),
    ];
    vi.stubGlobal("fetch", vi.fn(async () => responses.shift() as Response));
    const client = createHttpClient();
    expect((await client.getJob("batch-1"))?.progress).toEqual({ done: 2, total: 3, unit: "member" });
    expect((await client.getJob("batch-1"))?.progress).toBeUndefined();
  });
});
