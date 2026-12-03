import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readResearchSweep, SweepRefused, type ResearchSweep } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Parameter and cost sweep (F24): one research.sweep job runs every variant
 * of the pack's declared parameters at each cost scenario and records every
 * trial. Research shows it behind the Advanced disclosure, labelled backtest
 * and simulated from the engine's own labels: the total trial count beside
 * the best trial, the trials one declared step from the best, the best under
 * each cost scenario, the holdout scored once for the best, and every trial
 * with its result, its value of the selection metric and its run id.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. Every
 * figure below is a synthetic backtest fixture, never market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const T0 = 1_772_409_600_000;
const HOUR_MS = 3_600_000;
const RUN = (n: number): string => n.toString(16).padStart(64, "0");

type Wire = Record<string, unknown>;

function ref(trialId: string, stop: number, account: number, value: number | null, scenario = 0): Wire {
  return {
    trial_id: trialId,
    parameters: { "risk.stop.pct": stop, "risk.max_account_pct": account },
    cost_scenario: scenario,
    state: "succeeded",
    code: null,
    metric_value: value,
    run_id: RUN(Number(trialId.slice(1))),
  };
}

function metrics(totalReturn: number): Wire {
  return {
    total_return_pct: totalReturn,
    cagr_pct: null,
    max_drawdown_pct: 0.73,
    return_to_dd: null,
    per_year: { "2026": totalReturn },
    trade_count: 1,
    exposure_pct: 30,
    buy_and_hold: {},
  };
}

function trial(index: number, stop: number, account: number, scenario: number, overrides: Wire = {}): Wire {
  const id = `t${String(index + 1).padStart(2, "0")}`;
  const fees = [
    [10, 20],
    [0, 0],
  ][scenario];
  return {
    trial_id: id,
    index,
    parameters: { "risk.stop.pct": stop, "risk.max_account_pct": account },
    grid_position: [0, 0],
    cost_scenario: scenario,
    fee_bps: fees[0],
    slippage_bps: fees[1],
    pack_sha256: "e".repeat(64),
    config_sha256: "f".repeat(64),
    state: "succeeded",
    code: null,
    message: null,
    run_id: RUN(index + 1),
    run: { run_id: RUN(index + 1), state: "succeeded" },
    metrics: metrics(1 + index / 100),
    label: "development",
    ...overrides,
  };
}

/** Two stops times two account shares at two cost scenarios: eight trials. */
function wireSweep(state = "succeeded", overrides: Wire = {}): Wire {
  const trials = [
    trial(0, 5, 50, 0, { metrics: metrics(0.95) }),
    trial(1, 5, 50, 1, { metrics: metrics(1.2) }),
    trial(2, 5, 100, 0, { metrics: metrics(1.889) }),
    trial(3, 5, 100, 1, { metrics: metrics(2.345) }),
    trial(4, 50, 50, 0, {
      state: "failed",
      code: "job_failed",
      message: "This run failed.",
      metrics: null,
      run: { run_id: null, state: "failed" },
      run_id: null,
    }),
    trial(5, 50, 50, 1, {
      state: "cancelled",
      code: "cancelled",
      message: "The sweep was cancelled before this trial's result was kept.",
      metrics: null,
      run: { run_id: null, state: "cancelled" },
      run_id: null,
      label: "development",
    }),
    trial(6, 50, 100, 0, { metrics: metrics(1.889) }),
    trial(7, 50, 100, 1, { metrics: metrics(2.3) }),
  ];
  return {
    schema_version: "1",
    job_id: "sweep-1",
    state,
    sweep: {
      basis: "backtest",
      labels: ["simulated"],
      selection: {
        metric: "total_return_pct",
        direction: "higher",
        cost_scenario: 0,
        rule: "The best trial has the best value of the selection metric among the trials at the first cost scenario.",
      },
      parameters: [
        { path: "risk.stop.pct", type: "number", values: [5, 50] },
        { path: "risk.max_account_pct", type: "integer", values: [50, 100] },
      ],
      cost_scenarios: [
        { index: 0, fee_bps: 10, slippage_bps: 20 },
        { index: 1, fee_bps: 0, slippage_bps: 0 },
      ],
      complete: true,
      trial_count: 8,
      best: ref("t03", 5, 100, 1.889),
      neighbours: [
        {
          path: "risk.stop.pct",
          best_value: 5,
          lower: null,
          higher: { ...ref("t07", 50, 100, 1.889), value: 50 },
        },
        {
          path: "risk.max_account_pct",
          best_value: 100,
          lower: { ...ref("t01", 5, 50, 0.95), value: 50 },
          higher: null,
        },
      ],
      best_by_cost_scenario: [
        { index: 0, fee_bps: 10, slippage_bps: 20, best: ref("t03", 5, 100, 1.889) },
        { index: 1, fee_bps: 0, slippage_bps: 0, best: ref("t04", 5, 100, 2.345, 1) },
      ],
      holdout: {
        status: "scored",
        code: null,
        message: null,
        trial_id: "t03",
        window: { from_ms: T0 + 22 * HOUR_MS, to_ms: T0 + 23 * HOUR_MS },
        run_id: RUN(99),
        run: { run_id: RUN(99), state: "succeeded" },
        metrics: metrics(-0.26905917),
        reveal: { count: 1, revealed_at: "2026-12-01T00:00:00Z" },
        label: "confirmation — holdout revealed 1 time",
      },
      coverage: null,
      trials,
      ledger: [],
      note: null,
      ...overrides,
    },
  };
}

function sweepOf(wire: unknown): ResearchSweep {
  const sweep = readResearchSweep(wire);
  if (sweep === null) {
    throw new Error("fixture sweep did not read");
  }
  return sweep;
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  const stored: StoredResult = { legacy_receipt: {}, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-single", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "sweep-1", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitSweep: vi.fn().mockResolvedValue({ id: "sweep-1", state: "running" }),
    getSweep: vi.fn().mockResolvedValue(sweepOf(wireSweep())),
    ...overrides,
  };
}

function setField(label: RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function panel(): HTMLElement {
  return screen.getByTestId("research-sweep");
}

async function renderSetup(client: ResearchClient): Promise<void> {
  render(<ResearchView client={client} revisionId="rev-sweep" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  setField(/dataset path/i, "fixtures/synthetic.csv");
  setField(/^from$/i, String(T0 + 3 * HOUR_MS));
  setField(/^to$/i, String(T0 + 21 * HOUR_MS));
}

function addScenario(fee: string, slippage: string): void {
  setField(/scenario fee/i, fee);
  setField(/scenario slippage/i, slippage);
  fireEvent.click(within(panel()).getByRole("button", { name: "Add cost scenario" }));
}

async function runSweep(client: ResearchClient): Promise<HTMLElement> {
  await renderSetup(client);
  fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
  fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
  return await screen.findByTestId("research-sweep-result");
}

function row(id: string): HTMLElement {
  return screen.getByTestId(`research-sweep-trial-${id}`);
}

function cell(id: string, key: string): HTMLElement {
  return within(row(id)).getByTestId(`research-sweep-trial-${id}-${key}`);
}

describe("Research sweep: every trial, the best and its neighbours", () => {
  it("sits behind an Advanced disclosure labelled backtest and simulated", async () => {
    const client = makeClient();
    render(<ResearchView client={client} revisionId="rev-sweep" />);
    const disclosure = within(panel()).getByTestId("research-sweep-disclosure");
    const toggle = within(disclosure).getByTestId("research-sweep-disclosure-toggle");
    expect(toggle.textContent).toContain("Parameter and cost sweep");
    expect(toggle.textContent).toContain("Advanced");
    expect(toggle.textContent).toContain("Backtest · simulated");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(within(disclosure).getByTestId("research-sweep-disclosure-body").hidden).toBe(true);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(within(panel()).getByTestId("research-sweep-basis-note").textContent).toBe(
      "Backtest, simulated: never market performance.",
    );
  });

  it("submits one sweep with the setup's strategy, data, window and holdout, the metric and the cost scenarios", async () => {
    const client = makeClient();
    await renderSetup(client);
    setField(/holdout from/i, String(T0 + 22 * HOUR_MS));
    setField(/holdout to/i, String(T0 + 23 * HOUR_MS));
    fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
    fireEvent.change(within(panel()).getByLabelText("Pick the best by"), { target: { value: "max_drawdown_pct" } });
    addScenario("10", "20");
    addScenario("0", "0");
    // A repeat and a value past 1000 bps are refused in place.
    addScenario("0", "0");
    expect(within(panel()).getByTestId("research-sweep-error").textContent).toBe(
      "This cost scenario is already in the list.",
    );
    addScenario("1001", "0");
    expect(within(panel()).getByTestId("research-sweep-error").textContent).toBe(
      "Scenario fee and slippage must be whole basis points from 0 to 1000.",
    );
    addScenario("50", "50");
    fireEvent.click(within(panel()).getByRole("button", { name: "Remove cost scenario 3" }));
    expect(within(panel()).getByTestId("research-sweep-scenarios").querySelectorAll("li")).toHaveLength(2);

    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    expect(client.submitSweep).toHaveBeenCalledTimes(1);
    expect(client.submitSweep).toHaveBeenCalledWith({
      selectionMetric: "max_drawdown_pct",
      datasetPath: "fixtures/synthetic.csv",
      costScenarios: [
        { feeBps: 10, slippageBps: 20 },
        { feeBps: 0, slippageBps: 0 },
      ],
      fromMs: T0 + 3 * HOUR_MS,
      toMs: T0 + 21 * HOUR_MS,
      holdoutFromMs: T0 + 22 * HOUR_MS,
      holdoutToMs: T0 + 23 * HOUR_MS,
      revisionId: "rev-sweep",
      venue: "kraken",
      pair: "SUIUSD",
    });
    // A sweep is its own job: no single run was submitted.
    expect(client.submitRun).not.toHaveBeenCalled();
    expect(client.getSweep).toHaveBeenCalledWith("sweep-1");
    expect(within(panel()).getByTestId("research-sweep-job-id").textContent).toBe("sweep job sweep-1");
  });

  it("without cost scenarios runs at the setup's fee and slippage", async () => {
    const client = makeClient();
    await renderSetup(client);
    setField(/fee basis points/i, "26");
    fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    const request = vi.mocked(client.submitSweep!).mock.calls[0][0];
    expect(request.costScenarios).toBeUndefined();
    expect(request.feeBps).toBe(26);
    expect(request.selectionMetric).toBe("total_return_pct");
  });

  it("shows the total trial count beside the best trial, rounded only for the screen", async () => {
    await runSweep(makeClient());
    const line = screen.getByTestId("research-sweep-best-line");
    expect(within(line).getByTestId("research-sweep-trial-count").textContent).toBe("8 trials");
    expect(within(line).getByTestId("research-sweep-best").textContent).toBe(
      "t03 · risk.stop.pct 5, risk.max_account_pct 100 · 1.89%",
    );
    expect(within(line).getByTestId("research-sweep-best-value").getAttribute("title")).toBe("1.889");
    expect(screen.getByTestId("research-sweep-selection").textContent).toBe(
      "Picked by Total return (higher is better) under scenario 1, on the setup's window only. A tie goes to the earliest trial.",
    );
    expect(screen.getByTestId("research-sweep-summary").textContent).toBe("Sweep finished: 8 of 8 trials on record.");
    const labels = screen.getAllByTestId("research-sweep-label").map((label) => label.textContent);
    expect(labels).toEqual(["Simulated"]);
    expect(screen.getByTestId("research-sweep-basis").textContent).toBe("Backtest");
    expect(screen.getByTestId("research-sweep-honesty").textContent).toBe(
      "Backtest / pinned fixture — not live market performance.",
    );
  });

  it("lists the trials one declared step away from the best on each parameter", async () => {
    await runSweep(makeClient());
    const stop = screen.getByTestId("research-sweep-neighbour-risk.stop.pct");
    expect(stop.textContent).toContain("risk.stop.pct (best 5)");
    expect(within(stop).getByTestId("research-sweep-neighbour-risk.stop.pct-lower").textContent).toBe(
      "none declared",
    );
    expect(within(stop).getByTestId("research-sweep-neighbour-risk.stop.pct-higher").textContent).toBe(
      "t07 · risk.stop.pct 50, risk.max_account_pct 100 · 1.89%",
    );
    const account = screen.getByTestId("research-sweep-neighbour-risk.max_account_pct");
    expect(within(account).getByTestId("research-sweep-neighbour-risk.max_account_pct-lower").textContent).toBe(
      "t01 · risk.stop.pct 5, risk.max_account_pct 50 · 0.95%",
    );
    expect(within(account).getByTestId("research-sweep-neighbour-risk.max_account_pct-higher").textContent).toBe(
      "none declared",
    );
  });

  it("shows the best parameters under each cost scenario", async () => {
    await runSweep(makeClient());
    const first = screen.getByTestId("research-sweep-cost-best-0");
    expect(first.textContent).toContain("Scenario 1 (fee 10 bps, slippage 20 bps)");
    expect(within(first).getByTestId("research-sweep-cost-best-0-trial").textContent).toBe(
      "t03 · risk.stop.pct 5, risk.max_account_pct 100 · 1.89%",
    );
    const second = screen.getByTestId("research-sweep-cost-best-1");
    expect(second.textContent).toContain("Scenario 2 (fee 0 bps, slippage 0 bps)");
    // Rounded half to even by the shared format helper; the exact value is the title.
    expect(within(second).getByTestId("research-sweep-cost-best-1-trial").textContent).toBe(
      "t04 · risk.stop.pct 5, risk.max_account_pct 100 · 2.34%",
    );
    expect(within(second).getByTestId("research-sweep-cost-best-1-trial-value").getAttribute("title")).toBe("2.345");
  });

  it("lists every trial: scored, failed and cancelled ones, each with its words and run id", async () => {
    await runSweep(makeClient());
    const table = screen.getByTestId("research-sweep-trials");
    expect(table.querySelectorAll("tbody tr")).toHaveLength(8);
    expect(cell("t01", "result").textContent).toBe("Scored");
    expect(cell("t01", "parameters").textContent).toBe("risk.stop.pct 5, risk.max_account_pct 50");
    expect(cell("t01", "costs").textContent).toBe("fee 10 bps, slippage 20 bps");
    expect(cell("t01", "metric").textContent).toBe("0.95%");
    expect(cell("t01", "run-id").textContent).toBe(RUN(1));
    expect(cell("t01", "label").textContent).toBe("development");
    // Plain words on screen; the engine's code stays one click away under Details.
    expect(cell("t01", "result").textContent).toBe("Scored");
    expect(within(row("t01")).queryByTestId("research-sweep-trial-t01-details")).toBeNull();
    expect(cell("t05", "result-words").textContent).toBe("Failed: This run failed.");
    const details = cell("t05", "details") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(details.querySelector("summary")?.textContent).toBe("Details");
    expect(details.querySelector("code")?.textContent).toBe("job_failed");
    expect(cell("t05", "result-words").textContent).not.toContain("job_failed");
    expect(cell("t05", "metric").textContent).toBe("unavailable");
    expect(cell("t05", "run-id").textContent).toBe("unavailable");
    expect(cell("t06", "result-words").textContent).toBe(
      "Cancelled: The sweep was cancelled before this trial's result was kept.",
    );
    expect(cell("t06", "details").querySelector("code")?.textContent).toBe("cancelled");
    expect(cell("t06", "metric").textContent).toBe("unavailable");
    // The metric column is named after the selection metric.
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Trial",
      "Parameters",
      "Costs",
      "Result",
      "Total return",
      "Run id",
    ]);
  });

  it("shows the holdout scored once for the best, labelled a confirmation", async () => {
    await runSweep(makeClient());
    const holdout = screen.getByTestId("research-sweep-holdout");
    expect(holdout.textContent).toContain("Holdout scored once, for t03: Total return");
    expect(within(holdout).getByTestId("research-sweep-holdout-value").textContent).toBe("-0.27%");
    expect(within(holdout).getByTestId("research-sweep-holdout-value").getAttribute("title")).toBe("-0.26905917");
    expect(within(holdout).getByTestId("research-sweep-holdout-label").textContent).toBe(
      "confirmation — holdout revealed 1 time",
    );
  });

  it("says plainly when the strategy has no lock and no reveal was recorded", async () => {
    const noLock =
      "No holdout is locked for sma-cross on kraken SUIUSD 1h, so no holdout was scored and no reveal was recorded. Every trial here is in-sample.";
    const client = makeClient({
      getSweep: vi.fn().mockResolvedValue(
        sweepOf(
          wireSweep("succeeded", {
            holdout: {
              status: "no_lock",
              code: "holdout_not_locked",
              message: noLock,
              trial_id: "t03",
              window: null,
              run_id: null,
              run: null,
              metrics: null,
              reveal: null,
              label: null,
            },
          }),
        ),
      ),
    });
    await runSweep(client);
    expect(screen.getByTestId("research-sweep-holdout-words").textContent).toBe(noLock);
    const details = screen.getByTestId("research-sweep-holdout-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.querySelector("code")?.textContent).toBe("holdout_not_locked");
    expect(screen.queryByTestId("research-sweep-holdout-label")).toBeNull();
  });

  it("names no best when the sweep stopped early, and keeps every trial on record", async () => {
    const stopped = wireSweep("cancelled", { complete: false, best: null, neighbours: [], best_by_cost_scenario: [] });
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "sweep-1", state: "cancelled" }),
      getSweep: vi.fn().mockResolvedValue(sweepOf(stopped)),
    });
    await runSweep(client);
    expect(screen.getByTestId("research-sweep-best").textContent).toBe(
      "No best trial: the sweep did not run every trial.",
    );
    expect(screen.getByTestId("research-sweep-trial-count").textContent).toBe("8 trials");
    expect(screen.queryByTestId("research-sweep-neighbours")).toBeNull();
    expect(screen.getByTestId("research-sweep-summary").textContent).toBe("Sweep cancelled: 8 of 8 trials on record.");
  });

  it("keeps every Details disclosure out of a paragraph, so the HTML stays valid", async () => {
    const refused = wireSweep("succeeded", {
      holdout: {
        status: "refused",
        code: "best_trial_scored_holdout",
        message: "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars the best trial already scored.",
        trial_id: "t03",
        window: null,
        run_id: null,
        run: null,
        metrics: null,
        reveal: null,
        label: null,
      },
    });
    await runSweep(makeClient({ getSweep: vi.fn().mockResolvedValue(sweepOf(refused)) }));
    const holdout = screen.getByTestId("research-sweep-holdout");
    expect(holdout.tagName).toBe("DIV");
    expect(within(holdout).getByTestId("research-sweep-holdout-details").tagName).toBe("DETAILS");
    // <details> is flow content: it may not sit inside a <p> anywhere in the sweep.
    expect(panel().querySelectorAll("p details")).toHaveLength(0);
    expect(panel().querySelectorAll("details").length).toBeGreaterThan(1);
  });

  it("says why a cancelled sweep still holds a scored holdout", async () => {
    const note =
      "The cancel arrived after the holdout was scored and its reveal recorded, so it stopped nothing: every trial and the holdout result are on record.";
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "sweep-1", state: "cancelled" }),
      getSweep: vi.fn().mockResolvedValue(sweepOf(wireSweep("cancelled", { note }))),
    });
    await runSweep(client);
    expect(screen.getByTestId("research-sweep-note").textContent).toBe(note);
    expect(screen.getByTestId("research-sweep-holdout-label").textContent).toBe(
      "confirmation — holdout revealed 1 time",
    );
  });

  it("shows no note for a sweep whose state and record agree", async () => {
    await runSweep(makeClient());
    expect(screen.queryByTestId("research-sweep-note")).toBeNull();
  });

  it("follows a running sweep with its trial progress and offers Cancel sweep", async () => {
    let state = "running";
    const client = makeClient({
      getJob: vi.fn().mockImplementation(async () => ({
        id: "sweep-1",
        state,
        progress: { done: 3, total: 8, unit: "trial" },
      })),
    });
    await renderSetup(client);
    fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    expect((await screen.findByTestId("research-sweep-status")).textContent).toContain(
      "Running the sweep: 3 of 8 trials done…",
    );
    fireEvent.click(within(panel()).getByRole("button", { name: "Cancel sweep" }));
    await waitFor(() => expect(client.cancelJob).toHaveBeenCalledWith("sweep-1"));
    state = "cancelled";
    await screen.findByTestId("research-sweep-result");
  });

  it("shows a refused sweep in the server's fixed words", async () => {
    const words =
      "This sweep would run 72 trials (8 parameter combinations times 9 cost scenarios); at most 64 are allowed. Declare fewer values or list fewer cost scenarios.";
    const client = makeClient({ submitSweep: vi.fn().mockRejectedValue(new SweepRefused("sweep_too_large", words)) });
    await renderSetup(client);
    fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const error = await screen.findByTestId("research-sweep-job-error");
    expect(error.textContent).toContain(words);
    expect(client.getSweep).not.toHaveBeenCalled();
  });

  it("asks for a strategy and a dataset before it submits", async () => {
    const client = makeClient();
    render(<ResearchView client={client} />);
    fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    expect(within(panel()).getByTestId("research-sweep-error").textContent).toBe(
      "Enter a pack path above, or open a saved revision, to run a sweep.",
    );
    setField(/pack path/i, "packs/sweep.json");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    expect(within(panel()).getByTestId("research-sweep-error").textContent).toBe(
      "Enter a dataset path above to run a sweep.",
    );
    expect(client.submitSweep).not.toHaveBeenCalled();
  });
});

describe("Research sweep client", () => {
  it("reads a well-formed body and refuses a malformed one whole", () => {
    const sweep = sweepOf(wireSweep());
    expect(sweep.trials).toHaveLength(8);
    expect(sweep.trials[0].metric_value).toBe(0.95);
    expect(sweep.trials[4].metric_value).toBeNull();
    expect(sweep.best?.trial_id).toBe("t03");
    expect(sweep.holdout?.metric_value).toBe(-0.26905917);
    expect(sweep.note).toBeNull();
    // A server from before notes existed sends none: no note, not a malformed sweep.
    const older = JSON.parse(JSON.stringify(wireSweep())) as { sweep: Wire };
    delete older.sweep.note;
    expect(readResearchSweep(older)?.note).toBeNull();

    const body = wireSweep() as { sweep: Wire };
    const malformed: Array<(s: Wire) => void> = [
      (s) => (s.trial_count = 9),
      (s) => (s.trials = []),
      (s) => ((s.trials as Wire[])[2].index = 7),
      (s) => ((s.trials as Wire[])[0].state = "won"),
      (s) => ((s.trials as Wire[])[0].metrics = null),
      (s) => ((s.trials as Wire[])[4].metrics = metrics(1)),
      (s) => ((s.selection as Wire).direction = "sideways"),
      (s) => (s.cost_scenarios = []),
      (s) => ((s.neighbours as Wire[])[0].higher = { trial_id: "t07" }),
      (s) => (s.best = "t03"),
      (s) => (s.holdout = { status: "scored", window: { from_ms: "x" } }),
      (s) => (s.note = 7),
    ];
    for (const breakIt of malformed) {
      const copy = JSON.parse(JSON.stringify(body)) as { sweep: Wire };
      breakIt(copy.sweep);
      expect(readResearchSweep(copy)).toBeNull();
    }
    // A run id that is not a sha256 reads unavailable, never shown as one.
    const odd = JSON.parse(JSON.stringify(body)) as { sweep: Wire };
    (odd.sweep.trials as Wire[])[0].run_id = "../etc";
    expect(readResearchSweep(odd)?.trials[0].run_id).toBeNull();
  });

  it("posts one research.sweep job and reads its trials", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url === "/api/v1/research/jobs") {
        return new Response(JSON.stringify({ id: "sweep-1", state: "running" }), { status: 200 });
      }
      return new Response(JSON.stringify(wireSweep()), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = createHttpClient();
    const summary = await client.submitSweep!({
      selectionMetric: "total_return_pct",
      datasetPath: "fixtures/synthetic.csv",
      costScenarios: [{ feeBps: 10, slippageBps: 20 }],
      revisionId: "rev-sweep",
      fromMs: T0,
      toMs: T0 + HOUR_MS,
    });
    expect(summary).toEqual({ id: "sweep-1", state: "running" });
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({
      kind: "research.sweep",
      correlation_id: "research-ui",
      dataset_csv: "fixtures/synthetic.csv",
      selection_metric: "total_return_pct",
      cost_scenarios: [{ fee_bps: 10, slippage_bps: 20 }],
      revision_id: "rev-sweep",
      from_ms: T0,
      to_ms: T0 + HOUR_MS,
    });
    const sweep = await client.getSweep!("sweep 1");
    expect(calls[1].url).toBe("/api/v1/jobs/sweep%201/sweep");
    expect(sweep?.trial_count).toBe(8);
  });

  it("turns a 400 refusal into the server's fixed words", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({ schema_version: "1", code: "invalid_selection_metric", message: "Name the selection metric." }),
          { status: 400 },
        ),
      ),
    );
    const client = createHttpClient();
    await expect(
      client.submitSweep!({ selectionMetric: "sharpe", datasetPath: "x.csv", revisionId: "rev" }),
    ).rejects.toMatchObject({ code: "invalid_selection_metric", message: "Name the selection metric." });
  });
});
