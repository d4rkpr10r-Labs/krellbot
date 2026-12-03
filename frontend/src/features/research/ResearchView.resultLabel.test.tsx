import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createHttpClient,
  readResearchAnalytics,
  readResearchBatch,
  readResearchRunLabel,
  readUncertainty,
  type ResearchAnalytics,
  type ResearchBatch,
  type ResearchRunLabel,
  type ResearchUncertainty,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Uncertainty beside the result and a development or confirmation label (F20).
 *
 * The result shows, beside the round-trip sample line, the mean, standard
 * deviation and standard error of the per-round-trip return and a 95%
 * interval for the mean (from 30 round trips on), labelled simulated and read
 * on request from the analytics side-car's `uncertainty` block. The provenance
 * strip and each batch row show the run's label: `development`, or
 * `confirmation — holdout revealed N times`, read from
 * `GET /api/v1/jobs/{id}/label`.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in for
 * the loopback research API, and the client tests stub fetch.
 *
 * Fixtures: `threeTrips` is the `uncertainty` block the backend writes for the
 * trade-list fixture of tests/test_backtest_trade_excursions.py (three round
 * trips), and `sixtyFourTrips` the block for the 64-trip hand-worked fixture
 * of tests/test_research_trade_uncertainty_reference.py, both copied
 * verbatim. Every number is a synthetic backtest fixture, never market
 * performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const RUN_ID = "3f".repeat(32);
const T0 = Date.UTC(2026, 0, 1);
const HOUR_MS = 3_600_000;

const receipt = {
  engine_version: "0.9.7",
  pack_sha256: "abc",
  data_manifest_sha256: "feedface",
  venue: "kraken",
  pair: "SUIUSD",
  tf: "1h",
  from: "1970-01-01",
  to: "1970-01-01",
  fee_bps: 10,
  slippage_bps: 20,
  slippage_mult: 1.0,
  metrics: { total_return_pct: -19.0, trade_count: 3 },
  equity_curve: [0, -19.0],
};

const stored: StoredResult = { legacy_receipt: receipt, trace: [] };

const threeTrips: ResearchUncertainty = {
  round_trips: 3,
  mean_return_pct: "-6.62255545216895244113534805",
  stdev_return_pct: "6.782413603520176488429874048",
  stderr_return_pct: "3.915828319747753607307227339",
  min_round_trips_for_interval: 30,
  interval: null,
  interval_note: "too few round trips for an interval (3)",
};

const sixtyFourTrips: ResearchUncertainty = {
  round_trips: 64,
  mean_return_pct: "0.5",
  stdev_return_pct: "2.0",
  stderr_return_pct: "0.25",
  min_round_trips_for_interval: 30,
  interval: {
    confidence_pct: 95,
    z: "1.96",
    method: "normal_approximation",
    low_return_pct: "0.0100",
    high_return_pct: "0.9900",
  },
  interval_note: null,
};

/** The wire form of an uncertainty block: the side-car also names what it measures. */
function wireUncertainty(u: ResearchUncertainty): Record<string, unknown> {
  return { measure: "round_trip_return_pct", stdev_kind: "sample", ...u };
}

const baseAnalytics: ResearchAnalytics = {
  basis: "backtest",
  tf: "1h",
  trades: [],
  open_trade: null,
  missed_entries: [],
  risk: {
    return_count: 17,
    bars_per_year: "8766",
    volatility_pct: null,
    sharpe: null,
    sortino: null,
    longest_drawdown: { bars: 0, start_ts_ms: null, end_ts_ms: null, recovered: null },
    trade_count: 0,
    wins: 0,
    losses: 0,
    win_rate_pct: null,
    profit_factor: null,
    expectancy: null,
  },
};

function withUncertainty(u: ResearchUncertainty | null): ResearchAnalytics {
  return { ...baseAnalytics, uncertainty: u };
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-label", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "job-label", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getRun: vi.fn().mockResolvedValue({ run_id: RUN_ID, variants_tried: 1 }),
    getRunLabel: vi.fn().mockResolvedValue({ label: "development", members: null }),
    getAnalytics: vi.fn().mockResolvedValue(withUncertainty(threeTrips)),
    ...overrides,
  };
}

function fillForm(): void {
  fireEvent.change(screen.getByLabelText(/dataset path/i), {
    target: { value: "fixtures/synthetic.csv" },
  });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), {
    target: { value: "10" },
  });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
}

async function runAndShowResult(client: ResearchClient): Promise<HTMLElement> {
  render(<ResearchView client={client} />);
  fillForm();
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  return await screen.findByTestId("research-result");
}

function text(testId: string): string | null {
  return screen.getByTestId(testId).textContent;
}

function labelText(): string | null {
  return text("research-result-context-label");
}

function showRunIdentity(): void {
  fireEvent.click(screen.getByRole("button", { name: "Show run identity" }));
}

function showUncertainty(): void {
  fireEvent.click(screen.getByRole("button", { name: "Show uncertainty" }));
}

describe("Research result label: development or confirmation", () => {
  it("shows the run's label as its own provenance item, read with the run identity", async () => {
    const client = makeClient();
    const result = await runAndShowResult(client);
    const strip = within(result).getByTestId("research-result-context");

    // Nothing is read until the reader asks, as for the run id.
    expect(labelText()).toBe("not loaded");
    expect(client.getRunLabel).not.toHaveBeenCalled();

    showRunIdentity();
    await waitFor(() => {
      expect(within(strip).getByTestId("research-result-context-label").textContent).toBe("development");
    });
    expect(strip.textContent).toContain("Development or confirmation");
    expect(client.getRunLabel).toHaveBeenCalledTimes(1);
    expect(client.getRunLabel).toHaveBeenCalledWith("job-label");
    expect(client.getRun).toHaveBeenCalledTimes(1);
    expect(text("research-result-context-run-id")).toBe(RUN_ID);
    expect(screen.queryByTestId("research-result-context-run-load")).toBeNull();
  });

  it("names a confirmation run with the reveal count the server recorded", async () => {
    await runAndShowResult(
      makeClient({
        getRunLabel: vi
          .fn()
          .mockResolvedValue({ label: "confirmation — holdout revealed 2 times", members: null }),
      }),
    );
    showRunIdentity();
    await waitFor(() => {
      expect(labelText()).toBe("confirmation — holdout revealed 2 times");
    });
  });

  it("shows a refused confirmation's own words, never a confirmation", async () => {
    await runAndShowResult(
      makeClient({
        getRunLabel: vi
          .fn()
          .mockResolvedValue({ label: "confirmation refused — no reveal recorded", members: null }),
      }),
    );
    showRunIdentity();
    await waitFor(() => {
      expect(labelText()).toBe("confirmation refused — no reveal recorded");
    });
  });

  it("reads a missing label as unavailable and a failed read with a retry of the label alone", async () => {
    const getRunLabel = vi
      .fn()
      .mockRejectedValueOnce(new Error("request failed: 500"))
      .mockResolvedValueOnce({ label: "development", members: null });
    const client = makeClient({ getRunLabel });
    await runAndShowResult(client);
    showRunIdentity();
    const error = await screen.findByTestId("research-result-context-label-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("request failed: 500");
    expect(labelText()).toBe("read failed");
    // The run id read fine and stays; the control stays on offer for the label.
    expect(text("research-result-context-run-id")).toBe(RUN_ID);

    showRunIdentity();
    await waitFor(() => {
      expect(labelText()).toBe("development");
    });
    expect(getRunLabel).toHaveBeenCalledTimes(2);
    expect(client.getRun).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("research-result-context-label-error")).toBeNull();
  });

  it("reads a label the server does not have (404) as unavailable", async () => {
    await runAndShowResult(makeClient({ getRunLabel: vi.fn().mockResolvedValue(null) }));
    showRunIdentity();
    await waitFor(() => {
      expect(labelText()).toBe("unavailable");
    });
  });

  it("without a label reader the item says unavailable and the run identity works as before", async () => {
    const client = makeClient({ getRunLabel: undefined });
    await runAndShowResult(client);
    expect(labelText()).toBe("unavailable");
    showRunIdentity();
    await waitFor(() => {
      expect(text("research-result-context-run-id")).toBe(RUN_ID);
    });
    expect(screen.queryByTestId("research-result-context-run-load")).toBeNull();
  });
});

describe("Research uncertainty beside the sample line", () => {
  it("sits right after the sample line, which stays as it was, and reads nothing until asked", async () => {
    const client = makeClient();
    const result = await runAndShowResult(client);
    const sample = within(result).getByTestId("research-result-sample");
    expect(sample.textContent).toBe(
      "3 round trips, 1970-01-01 to 1970-01-01; no statistical confidence computed",
    );
    const line = within(result).getByTestId("research-result-uncertainty");
    expect(sample.nextElementSibling).toBe(line);
    expect(text("research-result-uncertainty-text")).toBe(
      "Simulated return per round trip: uncertainty not loaded",
    );
    expect(client.getAnalytics).not.toHaveBeenCalled();
  });

  it("below 30 round trips shows mean, spread and error rounded, and says why there is no interval", async () => {
    const client = makeClient();
    await runAndShowResult(client);
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip, 3 round trips: mean -6.62%, standard deviation 6.78%, " +
          "standard error 3.92%; too few round trips for an interval (3)",
      );
    });
    // The exact wire values stay one hover away.
    expect(screen.getByTestId("research-result-uncertainty-text").title).toBe(
      "mean -6.62255545216895244113534805; sample standard deviation 6.782413603520176488429874048; " +
        "standard error 3.915828319747753607307227339",
    );
    expect(client.getAnalytics).toHaveBeenCalledTimes(1);
    expect(client.getAnalytics).toHaveBeenCalledWith("job-label");
    expect(screen.queryByTestId("research-result-uncertainty-load")).toBeNull();
  });

  it("from 30 round trips shows the 95% interval for the mean", async () => {
    await runAndShowResult(makeClient({ getAnalytics: vi.fn().mockResolvedValue(withUncertainty(sixtyFourTrips)) }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip, 64 round trips: mean 0.50%, standard deviation 2.00%, " +
          "standard error 0.25%; 95% interval for the mean 0.01% to 0.99% (normal approximation)",
      );
    });
    expect(screen.getByTestId("research-result-uncertainty-text").title).toContain(
      "interval 0.0100 to 0.9900 (z = 1.96)",
    );
  });

  it("one round trip has a mean but no spread, and none has no mean", async () => {
    const one: ResearchUncertainty = {
      ...threeTrips,
      round_trips: 1,
      mean_return_pct: "2.25",
      stdev_return_pct: null,
      stderr_return_pct: null,
      interval_note: "too few round trips for an interval (1)",
    };
    await runAndShowResult(makeClient({ getAnalytics: vi.fn().mockResolvedValue(withUncertainty(one)) }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip, 1 round trip: mean 2.25%, standard deviation and standard " +
          "error need 2 round trips; too few round trips for an interval (1)",
      );
    });
    cleanup();

    const none: ResearchUncertainty = {
      ...one,
      round_trips: 0,
      mean_return_pct: null,
      interval_note: "too few round trips for an interval (0)",
    };
    await runAndShowResult(makeClient({ getAnalytics: vi.fn().mockResolvedValue(withUncertainty(none)) }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip, 0 round trips: no mean without a closed round trip; " +
          "too few round trips for an interval (0)",
      );
    });
  });

  it("an older side-car without the block, or none at all, reads unavailable", async () => {
    // The side-car M29.3 wrote before the uncertainty block existed.
    await runAndShowResult(makeClient({ getAnalytics: vi.fn().mockResolvedValue(baseAnalytics) }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip: uncertainty unavailable",
      );
    });
    expect(screen.queryByTestId("research-result-uncertainty-load")).toBeNull();
    cleanup();

    await runAndShowResult(makeClient({ getAnalytics: vi.fn().mockResolvedValue(null) }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip: uncertainty unavailable",
      );
    });
    cleanup();

    await runAndShowResult(makeClient({ getAnalytics: undefined }));
    expect(text("research-result-uncertainty-text")).toBe(
      "Simulated return per round trip: uncertainty unavailable",
    );
    expect(screen.queryByRole("button", { name: "Show uncertainty" })).toBeNull();
  });

  it("holds the control busy while reading and offers it again after a failure", async () => {
    let resolve!: (value: ResearchAnalytics) => void;
    const getAnalytics = vi
      .fn()
      .mockRejectedValueOnce(new Error("request failed: 500"))
      .mockReturnValueOnce(new Promise<ResearchAnalytics>((r) => (resolve = r)));
    await runAndShowResult(makeClient({ getAnalytics }));
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toBe(
        "Simulated return per round trip: uncertainty read failed",
      );
    });
    showUncertainty();
    const control = await screen.findByRole("button", { name: "Loading uncertainty…" });
    expect((control as HTMLButtonElement).disabled).toBe(true);
    expect(control.getAttribute("aria-busy")).toBe("true");
    resolve(withUncertainty(threeTrips));
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toContain("too few round trips for an interval (3)");
    });
  });

  it("is labelled simulated and claims no confidence interval, win rate or money", async () => {
    const result = await runAndShowResult(
      makeClient({ getAnalytics: vi.fn().mockResolvedValue(withUncertainty(sixtyFourTrips)) }),
    );
    showUncertainty();
    await waitFor(() => {
      expect(text("research-result-uncertainty-text")).toMatch(/^Simulated /);
    });
    const honesty = within(result).getByTestId("research-result-honesty");
    const line = within(result).getByTestId("research-result-uncertainty");
    expect(honesty.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(line.textContent ?? "").not.toMatch(/confidence interval|win rate|\$/i);
  });
});

describe("Research batch rows: each member's label", () => {
  const RUN_A = "a1".repeat(32);
  const memberReceipt = {
    ...receipt,
    metrics: { total_return_pct: 1.5, max_drawdown_pct: 2, trade_count: 1, buy_and_hold: { return_pct: 3 } },
  };

  function wireMember(index: number, overrides: Record<string, unknown>): Record<string, unknown> {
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

  const batch = readResearchBatch({
    schema_version: "1",
    job_id: "batch-1",
    state: "succeeded",
    batch: {
      schema_version: "1",
      job_id: "batch-1",
      basis: "backtest",
      labels: ["simulated"],
      member_count: 3,
      members: [
        wireMember(0, { status: "ok", receipt: memberReceipt, run: { run_id: RUN_A, state: "succeeded" } }),
        wireMember(1, {
          status: "refused",
          code: "holdout_overlap",
          message: "This window overlaps the strategy's locked holdout.",
          run: { run_id: null, state: "failed" },
        }),
        wireMember(2, {}),
      ],
    },
  }) as ResearchBatch;

  const memberLabels: ResearchRunLabel = { label: "development", members: ["development", "development", null] };

  function batchClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
    return makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "batch-1", state: "succeeded" }),
      getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
      submitBatch: vi.fn().mockResolvedValue({ id: "batch-1", state: "running" }),
      getBatch: vi.fn().mockResolvedValue(batch),
      getRunLabel: vi.fn().mockResolvedValue(memberLabels),
      ...overrides,
    });
  }

  async function runBatch(client: ResearchClient): Promise<HTMLElement> {
    render(<ResearchView client={client} revisionId="rev-batch" />);
    const panel = screen.getByTestId("research-batch");
    await waitFor(() => {
      expect((within(panel).getByLabelText("Pair") as HTMLInputElement).value).toBe("SUIUSD");
    });
    fireEvent.change(screen.getByLabelText(/^timeframe$/i), { target: { value: "1h" } });
    fireEvent.change(screen.getByLabelText(/fee basis points/i), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "fixtures/synthetic.csv" } });
    fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: String(T0) } });
    fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: String(T0 + 23 * HOUR_MS) } });
    fireEvent.click(screen.getByRole("button", { name: "Add this window" }));
    fireEvent.click(within(panel).getByTestId("research-batch-run"));
    return await screen.findByTestId("research-batch-table");
  }

  it("shows each member's label in its row header and keeps the table's columns", async () => {
    const client = batchClient();
    const table = await runBatch(client);
    await waitFor(() => {
      expect(within(table).getByTestId("research-batch-member-0-label").textContent).toBe("development");
    });
    expect(within(table).getByTestId("research-batch-member-1-label").textContent).toBe("development");
    // A member that never ran has no run record, so no label.
    expect(within(table).queryByTestId("research-batch-member-2-label")).toBeNull();
    expect(client.getRunLabel).toHaveBeenCalledWith("batch-1");
    // The label rides in the row header: the columns stay as M29.5 drew them.
    const header = within(table).getByTestId("research-batch-member-0-window");
    expect(header.contains(within(table).getByTestId("research-batch-member-0-label"))).toBe(true);
    expect(within(table).getAllByRole("columnheader")).toHaveLength(8);
    expect(Array.from(table.querySelectorAll("tbody tr:first-child td"), (td) => td.getAttribute("data-label"))).toEqual([
      "Result",
      "Total return (%)",
      "Max drawdown",
      "Trade count",
      "Buy and hold return (%)",
      "Data coverage",
      "Run id",
    ]);
  });

  it("says the label is unavailable when it cannot be read", async () => {
    const table = await runBatch(batchClient({ getRunLabel: vi.fn().mockRejectedValue(new Error("request failed: 500")) }));
    await waitFor(() => {
      expect(within(table).getByTestId("research-batch-member-0-label").textContent).toBe("label read failed");
    });
    cleanup();
    const without = await runBatch(batchClient({ getRunLabel: undefined }));
    expect(within(without).getByTestId("research-batch-member-0-label").textContent).toBe("label unavailable");
  });
});

describe("Research label and uncertainty client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }

  it("reads the label route for the job", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        schema_version: "1",
        job_id: "job/1",
        label: "confirmation — holdout revealed 1 time",
        members: null,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = await createHttpClient().getRunLabel?.("job/1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs/job%2F1/label");
    expect(body).toEqual({ label: "confirmation — holdout revealed 1 time", members: null });
  });

  it("reads a missing label (404) as null", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ code: "label_unavailable" }, 404)));
    expect(await createHttpClient().getRunLabel?.("job-1")).toBeNull();
  });

  it("refuses a label body it cannot trust", () => {
    const members = [
      { index: 0, label: "development" },
      { index: 1, label: null },
    ];
    expect(readResearchRunLabel({ label: "development", members })).toEqual({
      label: "development",
      members: ["development", null],
    });
    expect(readResearchRunLabel({ label: "", members: null })).toBeNull();
    expect(readResearchRunLabel({ label: 3, members: null })).toBeNull();
    expect(readResearchRunLabel({ label: "x".repeat(121), members: null })).toBeNull();
    expect(readResearchRunLabel({ label: "development", members: "nope" })).toBeNull();
    expect(readResearchRunLabel({ label: "development", members: [{ index: 1, label: "development" }] })).toBeNull();
    expect(readResearchRunLabel(null)).toBeNull();
  });

  it("reads the uncertainty block exactly, and anything inconsistent as unavailable", () => {
    expect(readUncertainty(wireUncertainty(sixtyFourTrips))).toEqual(sixtyFourTrips);
    expect(readUncertainty(wireUncertainty(threeTrips))).toEqual(threeTrips);
    // A float where exact text belongs, an interval and a note at once, neither.
    expect(readUncertainty({ ...wireUncertainty(threeTrips), mean_return_pct: -6.6 })).toBeNull();
    expect(
      readUncertainty({ ...wireUncertainty(sixtyFourTrips), interval_note: "too few round trips for an interval (64)" }),
    ).toBeNull();
    expect(readUncertainty({ ...wireUncertainty(threeTrips), interval_note: null })).toBeNull();
    expect(readUncertainty({ ...wireUncertainty(threeTrips), round_trips: 2.5 })).toBeNull();
    expect(readUncertainty(null)).toBeNull();
  });

  it("keeps an older side-car as it was and reads a malformed block as unavailable on its own", () => {
    const wire = (extra: Record<string, unknown>) => ({ schema_version: "1", ...baseAnalytics, ...extra, job_id: "j" });
    const older = readResearchAnalytics(wire({}));
    expect(older).toEqual(baseAnalytics);
    expect(older !== null && "uncertainty" in older).toBe(false);
    expect(readResearchAnalytics(wire({ uncertainty: wireUncertainty(threeTrips) }))?.uncertainty).toEqual(threeTrips);
    const malformed = readResearchAnalytics(wire({ uncertainty: { round_trips: "3" } }));
    expect(malformed?.uncertainty).toBeNull();
    expect(malformed?.risk).toEqual(baseAnalytics.risk);
  });
});
