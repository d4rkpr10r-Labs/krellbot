import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  createHttpClient,
  readResearchWalkForward,
  WalkForwardRefused,
  type ResearchSweep,
  type ResearchWalkForward,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Walk-forward evaluation (M29.10): one research.walk_forward job rolls
 * in-sample / out-of-sample folds over the setup's window. Each fold runs the
 * sweep's grid on its in-sample bars, picks the best variant, and scores it
 * once on the bars right after. Research shows a fold table beside the sweep,
 * behind the Advanced disclosure: each fold's windows in local time, the
 * variant it chose, its in-sample and out-of-sample values and their gap, and
 * an aggregate row. Every figure is labelled simulated; the out-of-sample
 * figures are walk-forward out-of-sample, never a holdout confirmation.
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
const at = (bar: number): number => T0 + bar * HOUR_MS;
const RUN = (n: number): string => n.toString(16).padStart(64, "0");
const LOCKED_WORDS =
  "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars this walk-forward already scored: it was locked while the walk-forward ran. No further out-of-sample window was scored and no reveal was recorded.";

type Wire = Record<string, unknown>;

function metrics(totalReturn: number | null): Wire {
  return {
    total_return_pct: totalReturn,
    cagr_pct: null,
    max_drawdown_pct: 0.73,
    return_to_dd: null,
    per_year: {},
    trade_count: 1,
    exposure_pct: 30,
    buy_and_hold: {},
  };
}

const SELECTION = {
  metric: "total_return_pct",
  direction: "higher",
  cost_scenario: 0,
  rule: "The best trial has the best value of the selection metric among the trials at the first cost scenario.",
};

function trialId(fold: number, n: number): string {
  return `f0${fold}-t0${n}`;
}

function trial(fold: number, n: number, value: number, overrides: Wire = {}): Wire {
  return {
    trial_id: trialId(fold, n),
    index: n - 1,
    parameters: { "risk.max_account_pct": [25, 50, 100][n - 1] },
    grid_position: [n - 1],
    cost_scenario: 0,
    fee_bps: 10,
    slippage_bps: 20,
    pack_sha256: "e".repeat(64),
    config_sha256: "f".repeat(64),
    state: "succeeded",
    code: null,
    message: null,
    run_id: RUN(fold * 10 + n),
    run: { run_id: RUN(fold * 10 + n), state: "succeeded" },
    metrics: metrics(value),
    label: "development",
    ...overrides,
  };
}

function ref(fold: number, n: number, value: number): Wire {
  return {
    trial_id: trialId(fold, n),
    parameters: { "risk.max_account_pct": [25, 50, 100][n - 1] },
    cost_scenario: 0,
    state: "succeeded",
    code: null,
    metric_value: value,
    run_id: RUN(fold * 10 + n),
  };
}

/** A fold's in-sample sweep, as `GET /api/v1/jobs/{id}/sweep` serves one. */
function sweepView(fold: number, trials: Wire[], best: Wire | null, complete = true): Wire {
  return {
    basis: "backtest",
    labels: ["simulated"],
    selection: SELECTION,
    parameters: [{ path: "risk.max_account_pct", type: "integer", values: [25, 50, 100] }],
    cost_scenarios: [{ index: 0, fee_bps: 10, slippage_bps: 20 }],
    complete,
    trial_count: trials.length,
    best,
    neighbours: [],
    best_by_cost_scenario: [],
    holdout: null,
    coverage: null,
    trials,
    ledger: [],
    note: null,
  };
}

function scoredResult(fold: number, value: number): Wire {
  return {
    status: "scored",
    code: null,
    message: null,
    run_id: RUN(fold * 100),
    run: { run_id: RUN(fold * 100), state: "succeeded" },
    metrics: metrics(value),
    coverage: null,
    label: "development",
    kind: "walk_forward_out_of_sample",
    words: "walk-forward out-of-sample (simulated)",
  };
}

function gap(text: string | null): Wire {
  return { total_return_pct: text, cagr_pct: null, max_drawdown_pct: "0", return_to_dd: null };
}

/** Fold 1: in-sample bars 0-5, out-of-sample 6-9. It chose t03 (account 100): 1.889 in, -0.25 out. */
function foldOne(): Wire {
  return {
    fold: 1,
    in_sample: { from_ms: at(0), to_ms: at(5), bars: 6 },
    out_of_sample: { from_ms: at(6), to_ms: at(9), bars: 4 },
    chosen: ref(1, 3, 1.889),
    in_sample_metrics: metrics(1.889),
    out_of_sample_result: scoredResult(1, -0.25),
    gap: gap("2.139"),
    sweep: sweepView(1, [trial(1, 1, 0.4), trial(1, 2, 0.95), trial(1, 3, 1.889)], ref(1, 3, 1.889)),
  };
}

/** Fold 2: in-sample bars 4-9, out-of-sample 10-13. It chose t02 (account 50): 0.5 in, 0.75 out. */
function foldTwo(): Wire {
  return {
    fold: 2,
    in_sample: { from_ms: at(4), to_ms: at(9), bars: 6 },
    out_of_sample: { from_ms: at(10), to_ms: at(13), bars: 4 },
    chosen: ref(2, 2, 0.5),
    in_sample_metrics: metrics(0.5),
    out_of_sample_result: scoredResult(2, 0.75),
    gap: gap("-0.25"),
    sweep: sweepView(2, [trial(2, 1, 0.1), trial(2, 2, 0.5), trial(2, 3, 0.5)], ref(2, 2, 0.5)),
  };
}

function aggregate(): Wire {
  const none = { folds: 0, in_sample_mean: null, out_of_sample_mean: null, gap_mean: null };
  return {
    folds: 2,
    folds_scored: 2,
    metrics: {
      total_return_pct: { folds: 2, in_sample_mean: "1.1945", out_of_sample_mean: "0.25", gap_mean: "0.9445" },
      cagr_pct: none,
      max_drawdown_pct: { folds: 2, in_sample_mean: "0.73", out_of_sample_mean: "0.73", gap_mean: "0.00" },
      return_to_dd: none,
    },
    rule: "Each mean is over the folds whose out-of-sample run scored and that have both values.",
  };
}

const OUT_OF_SAMPLE_NOTE =
  "Walk-forward out-of-sample figures are simulated backtests of the bars right after each fold's in-sample window. They are not a holdout confirmation, no reveal is recorded for them, and they are never market performance.";

function wireWalkForward(state = "succeeded", overrides: Wire = {}, folds: Wire[] = [foldOne(), foldTwo()]): Wire {
  return {
    schema_version: "1",
    job_id: "wf-1",
    state,
    walk_forward: {
      basis: "backtest",
      labels: ["simulated"],
      out_of_sample: {
        kind: "walk_forward_out_of_sample",
        label: "walk-forward out-of-sample (simulated)",
        note: OUT_OF_SAMPLE_NOTE,
      },
      plan: {
        in_sample_bars: 6,
        out_of_sample_bars: 4,
        step_bars: 4,
        window_bars: 15,
        fold_count: folds.length,
        unused_bars: 1,
        unused_from_ms: at(14),
        unused_to_ms: at(14),
        rule: "Folds roll forward.",
      },
      selection: SELECTION,
      trial_count: 3 * folds.length,
      complete: true,
      stopped: null,
      folds,
      aggregate: aggregate(),
      gap_rule: "The gap is the chosen trial's in-sample value less its out-of-sample value.",
      ledger: [],
      note: null,
      ...overrides,
    },
  };
}

function walkForwardOf(wire: unknown): ResearchWalkForward {
  const walkForward = readResearchWalkForward(wire);
  if (walkForward === null) {
    throw new Error("fixture walk-forward did not read");
  }
  return walkForward;
}

/** A walk-forward stopped at fold 2 by a lock set mid-run: fold 2 not scored, no aggregate. */
function stoppedWire(): Wire {
  const second = foldTwo();
  second.out_of_sample_result = {
    status: "refused",
    code: "holdout_locked_mid_run",
    message: LOCKED_WORDS,
    run_id: null,
    run: null,
    metrics: null,
    coverage: null,
    label: null,
    kind: "walk_forward_out_of_sample",
    words: "walk-forward out-of-sample (simulated)",
  };
  second.gap = null;
  return wireWalkForward("failed", {
    complete: false,
    aggregate: null,
    stopped: {
      code: "holdout_locked_mid_run",
      message:
        "A holdout was locked while this walk-forward ran, over bars it scored or would score. Krellbot scored no further out-of-sample window and recorded no reveal; the folds it ran are on record.",
    },
  }, [foldOne(), second]);
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  const stored: StoredResult = { legacy_receipt: {}, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-single", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "wf-1", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitSweep: vi.fn().mockResolvedValue({ id: "sweep-1", state: "running" }),
    getSweep: vi.fn().mockResolvedValue(null as ResearchSweep | null),
    submitWalkForward: vi.fn().mockResolvedValue({ id: "wf-1", state: "running" }),
    getWalkForward: vi.fn().mockResolvedValue(walkForwardOf(wireWalkForward())),
    ...overrides,
  };
}

function setField(label: RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function panel(): HTMLElement {
  return screen.getByTestId("research-walk-forward");
}

async function renderSetup(client: ResearchClient): Promise<void> {
  render(<ResearchView client={client} revisionId="rev-wf" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  setField(/dataset path/i, "fixtures/synthetic.csv");
  setField(/^from$/i, String(at(0)));
  setField(/^to$/i, String(at(14)));
}

function setFolds(inBars: string, outBars: string): void {
  fireEvent.change(within(panel()).getByLabelText("In-sample bars"), { target: { value: inBars } });
  fireEvent.change(within(panel()).getByLabelText("Out-of-sample bars"), { target: { value: outBars } });
}

async function runWalkForward(client: ResearchClient): Promise<HTMLElement> {
  await renderSetup(client);
  fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
  setFolds("6", "4");
  fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
  return await screen.findByTestId("research-walk-forward-result");
}

function foldCell(fold: number, key: string): HTMLElement {
  return screen.getByTestId(`research-walk-forward-fold-${fold}-${key}`);
}

function windowText(from: number, to: number, bars: number): string {
  return `${plainTime(from).text} – ${plainTime(to).text} · ${bars} bars`;
}

describe("Research walk-forward: the fold table beside the sweep", () => {
  it("sits behind an Advanced disclosure labelled backtest and simulated, after the sweep", () => {
    const client = makeClient();
    render(<ResearchView client={client} revisionId="rev-wf" />);
    const disclosure = within(panel()).getByTestId("research-walk-forward-disclosure");
    const toggle = within(disclosure).getByTestId("research-walk-forward-disclosure-toggle");
    expect(toggle.textContent).toContain("Walk-forward");
    expect(toggle.textContent).toContain("Advanced");
    expect(toggle.textContent).toContain("Backtest · simulated");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(within(panel()).getByTestId("research-walk-forward-basis-note").textContent).toBe(
      "Backtest, simulated: never market performance, and never a holdout confirmation.",
    );
    // Beside the sweep: the next panel after it, its own panel, not nested in it.
    const sweep = screen.getByTestId("research-sweep");
    expect(sweep.nextElementSibling).toBe(panel());
    expect(sweep.contains(panel())).toBe(false);
  });

  it("submits one walk-forward with the setup's strategy, data, window, costs and holdout, and the fold lengths", async () => {
    const client = makeClient();
    await renderSetup(client);
    setField(/fee basis points/i, "10");
    setField(/holdout from/i, String(at(22)));
    setField(/holdout to/i, String(at(23)));
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    fireEvent.change(within(panel()).getByLabelText("Each fold picks the best by"), {
      target: { value: "max_drawdown_pct" },
    });
    setFolds("6", "4");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    await screen.findByTestId("research-walk-forward-result");
    expect(client.submitWalkForward).toHaveBeenCalledTimes(1);
    expect(client.submitWalkForward).toHaveBeenCalledWith({
      selectionMetric: "max_drawdown_pct",
      datasetPath: "fixtures/synthetic.csv",
      inSampleBars: 6,
      outOfSampleBars: 4,
      fromMs: at(0),
      toMs: at(14),
      feeBps: 10,
      slippageBps: undefined,
      holdoutFromMs: at(22),
      holdoutToMs: at(23),
      revisionId: "rev-wf",
      venue: "kraken",
      pair: "SUIUSD",
    });
    // A walk-forward is its own job: no single run and no sweep was submitted.
    expect(client.submitRun).not.toHaveBeenCalled();
    expect(client.submitSweep).not.toHaveBeenCalled();
    expect(client.getWalkForward).toHaveBeenCalledWith("wf-1");
    expect(within(panel()).getByTestId("research-walk-forward-job-id").textContent).toBe("walk-forward job wf-1");
  });

  it("asks for a strategy, a dataset and whole fold lengths before it submits", async () => {
    const client = makeClient();
    render(<ResearchView client={client} />);
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    const run = (): void => {
      fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    };
    const error = (): string | null => within(panel()).getByTestId("research-walk-forward-error").textContent;
    run();
    expect(error()).toBe("Enter a pack path above, or open a saved revision, to run a walk-forward.");
    setField(/pack path/i, "packs/walk.json");
    run();
    expect(error()).toBe("Enter a dataset path above to run a walk-forward.");
    setField(/dataset path/i, "fixtures/synthetic.csv");
    run();
    expect(error()).toBe("Fold lengths must be whole numbers of bars, 1 or more.");
    setFolds("6", "0");
    run();
    expect(error()).toBe("Fold lengths must be whole numbers of bars, 1 or more.");
    setFolds("6.5", "4");
    run();
    expect(error()).toBe("Fold lengths must be whole numbers of bars, 1 or more.");
    expect(client.submitWalkForward).not.toHaveBeenCalled();
  });

  it("shows each fold's windows in local time, the chosen parameters, both values and the gap", async () => {
    await runWalkForward(makeClient());
    const table = screen.getByTestId("research-walk-forward-folds");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Fold",
      "In-sample",
      "Out-of-sample",
      "Chosen",
      "In-sample Total return",
      "Out-of-sample Total return (simulated)",
      "Gap",
    ]);
    // Two folds and the aggregate row.
    expect(table.querySelectorAll("tbody tr")).toHaveLength(3);
    expect(foldCell(1, "name").textContent).toBe("Fold 13 of 3 trials on record");
    expect(foldCell(1, "trials").textContent).toBe("3 of 3 trials on record");
    expect(foldCell(1, "in-window").textContent).toBe(windowText(at(0), at(5), 6));
    expect(foldCell(1, "in-window").getAttribute("title")).toBe(
      `${new Date(at(0)).toISOString()} to ${new Date(at(5)).toISOString()}`,
    );
    expect(foldCell(1, "out-window").textContent).toBe(windowText(at(6), at(9), 4));
    expect(foldCell(2, "in-window").textContent).toBe(windowText(at(4), at(9), 6));
    expect(foldCell(2, "out-window").textContent).toBe(windowText(at(10), at(13), 4));
    expect(foldCell(1, "chosen").textContent).toBe("f01-t03 · risk.max_account_pct 100");
    expect(foldCell(2, "chosen").textContent).toBe("f02-t02 · risk.max_account_pct 50");
    // Rounded half to even only for the screen; the exact value is the title.
    expect(foldCell(1, "in-value").textContent).toBe("1.89%");
    expect(foldCell(1, "in-value").getAttribute("title")).toBe("1.889");
    expect(foldCell(1, "out-value-number").textContent).toBe("-0.25%");
    expect(foldCell(2, "out-value-number").textContent).toBe("0.75%");
    expect(foldCell(1, "gap").textContent).toBe("2.14%");
    expect(foldCell(1, "gap").getAttribute("title")).toBe("2.139");
    expect(foldCell(2, "gap").textContent).toBe("-0.25%");
  });

  it("adds an aggregate row: the in-sample mean, the out-of-sample mean and the mean gap", async () => {
    await runWalkForward(makeClient());
    const row = screen.getByTestId("research-walk-forward-aggregate");
    expect(within(row).getByRole("rowheader").textContent).toBe("All folds (mean)");
    expect(within(row).getByTestId("research-walk-forward-aggregate-folds").textContent).toBe("Mean of 2 of 2 folds");
    expect(within(row).getByTestId("research-walk-forward-aggregate-scored").textContent).toBe("2 of 2 folds scored");
    const inMean = within(row).getByTestId("research-walk-forward-aggregate-in-value");
    expect(inMean.textContent).toBe("1.19%");
    expect(inMean.getAttribute("title")).toBe("1.1945");
    expect(within(row).getByTestId("research-walk-forward-aggregate-out-value").textContent).toBe("0.25%");
    const gapMean = within(row).getByTestId("research-walk-forward-aggregate-gap");
    expect(gapMean.textContent).toBe("0.94%");
    expect(gapMean.getAttribute("title")).toBe("0.9445");
  });

  it("labels every figure simulated and the out-of-sample folds never a confirmation", async () => {
    await runWalkForward(makeClient());
    const labels = screen.getAllByTestId("research-walk-forward-label").map((label) => label.textContent);
    expect(labels).toEqual(["Simulated"]);
    expect(screen.getByTestId("research-walk-forward-basis").textContent).toBe("Backtest");
    expect(screen.getByTestId("research-walk-forward-out-of-sample-label").textContent).toBe(
      "Walk-forward out-of-sample (simulated)",
    );
    expect(screen.getByTestId("research-walk-forward-honesty").textContent).toBe(
      "Backtest / pinned fixture — not live market performance.",
    );
    expect(screen.getByTestId("research-walk-forward-note").textContent).toBe(OUT_OF_SAMPLE_NOTE);
    // Each scored fold's run carries the engine's label: development.
    expect(foldCell(1, "label").textContent).toBe("development");
    expect(foldCell(2, "label").textContent).toBe("development");
    const text = panel().textContent ?? "";
    expect(text).not.toContain("holdout revealed");
    expect(text).not.toMatch(/confirmation —/);
  });

  it("says the plan and the selection in plain words", async () => {
    await runWalkForward(makeClient());
    expect(screen.getByTestId("research-walk-forward-summary").textContent).toBe(
      "Walk-forward finished: 2 of 2 folds scored out-of-sample; 6 of 6 trials on record.",
    );
    expect(screen.getByTestId("research-walk-forward-plan").textContent).toBe(
      "Each fold has 6 in-sample bars, then 4 out-of-sample bars that start right after them. Each fold starts 4 bars after the one before. The last bar of the window fills no whole fold, so it was not used.",
    );
    expect(screen.getByTestId("research-walk-forward-selection").textContent).toBe(
      "Each fold picks by Total return (higher is better) on its in-sample bars only. A tie goes to the earliest trial. The gap is in-sample less out-of-sample.",
    );
    expect(screen.queryByTestId("research-walk-forward-stopped")).toBeNull();
  });

  it("shows a stopped walk-forward: the fold it refused in plain words, its code under a closed Details, and no aggregate", async () => {
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({
        id: "wf-1",
        state: "failed",
        error: {
          code: "holdout_locked_mid_run",
          message:
            "A holdout was locked while this walk-forward ran, over bars it scored or would score. Krellbot scored no further out-of-sample window and recorded no reveal; the folds it ran are on record.",
        },
      }),
      getWalkForward: vi.fn().mockResolvedValue(walkForwardOf(stoppedWire())),
    });
    await runWalkForward(client);
    // The failed job's own words, with its code one click away.
    const jobError = screen.getByTestId("research-walk-forward-job-error");
    expect(within(jobError).getByTestId("research-walk-forward-job-error-words").textContent).toContain(
      "Krellbot scored no further out-of-sample window and recorded no reveal",
    );
    expect(within(jobError).getByTestId("research-walk-forward-job-error-words").textContent).not.toContain(
      "holdout_locked_mid_run",
    );
    const jobDetails = within(jobError).getByTestId("research-walk-forward-job-error-details") as HTMLDetailsElement;
    expect(jobDetails.open).toBe(false);
    expect(jobDetails.querySelector("code")?.textContent).toBe("holdout_locked_mid_run");
    // The fold it refused: plain words, the code under a closed Details.
    expect(foldCell(2, "out-words").textContent).toBe(`Refused: ${LOCKED_WORDS}`);
    expect(foldCell(2, "out-words").textContent).not.toContain("holdout_locked_mid_run");
    const details = foldCell(2, "details") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(details.querySelector("summary")?.textContent).toBe("Details");
    expect(details.querySelector("code")?.textContent).toBe("holdout_locked_mid_run");
    expect(foldCell(2, "gap").textContent).toBe("unavailable");
    // The fold scored before it stands.
    expect(foldCell(1, "out-value-number").textContent).toBe("-0.25%");
    // No aggregate for a walk-forward that did not run every fold, said plainly.
    expect(screen.getByTestId("research-walk-forward-aggregate-words").textContent).toBe(
      "No aggregate: the walk-forward did not run every fold.",
    );
    expect(screen.getByTestId("research-walk-forward-stopped-words").textContent).toContain(
      "A holdout was locked while this walk-forward ran",
    );
    expect(
      (screen.getByTestId("research-walk-forward-stopped-details") as HTMLDetailsElement).open,
    ).toBe(false);
    expect(screen.getByTestId("research-walk-forward-summary").textContent).toBe(
      "Walk-forward failed: 1 of 2 folds scored out-of-sample; 6 of 6 trials on record.",
    );
    // <details> is flow content: none sits inside a <p> anywhere in the panel.
    expect(panel().querySelectorAll("p details")).toHaveLength(0);
  });

  it("says plainly when the walk-forward has no recorded folds", async () => {
    await renderSetup(makeClient({ getWalkForward: vi.fn().mockResolvedValue(null) }));
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    setFolds("6", "4");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    expect((await screen.findByTestId("research-walk-forward-unavailable")).textContent).toBe(
      "This walk-forward has no recorded folds.",
    );
    expect(screen.queryByTestId("research-walk-forward-folds")).toBeNull();
  });

  it("shows a refused walk-forward in the server's fixed words, its code under Details", async () => {
    const words =
      "This walk-forward would run 11 folds: the window holds 24 bars, and after the first 2 in-sample bars the other 22 hold 11 out-of-sample windows of 2 bars (22 / 2, rounded down). At most 8 folds are allowed. Narrow the window or use more out-of-sample bars per fold.";
    const client = makeClient({
      submitWalkForward: vi.fn().mockRejectedValue(new WalkForwardRefused("walk_forward_too_many_folds", words)),
    });
    await renderSetup(client);
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    setFolds("2", "2");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    const error = await screen.findByTestId("research-walk-forward-job-error");
    expect(within(error).getByTestId("research-walk-forward-job-error-words").textContent).toBe(words);
    expect(
      within(error).getByTestId("research-walk-forward-job-error-details").querySelector("code")?.textContent,
    ).toBe("walk_forward_too_many_folds");
    expect(client.getWalkForward).not.toHaveBeenCalled();
  });

  it("follows a running walk-forward with its trial progress and offers Cancel walk-forward", async () => {
    let state = "running";
    const client = makeClient({
      getJob: vi.fn().mockImplementation(async () => ({
        id: "wf-1",
        state,
        progress: { done: 3, total: 6, unit: "trial" },
      })),
    });
    await renderSetup(client);
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    setFolds("6", "4");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    expect((await screen.findByTestId("research-walk-forward-status")).textContent).toContain(
      "Running the walk-forward: 3 of 6 trials done…",
    );
    fireEvent.click(within(panel()).getByRole("button", { name: "Cancel walk-forward" }));
    await waitFor(() => expect(client.cancelJob).toHaveBeenCalledWith("wf-1"));
    state = "cancelled";
    await screen.findByTestId("research-walk-forward-result");
    // Once the job has ended there is nothing left to cancel.
    expect(within(panel()).queryByRole("button", { name: "Cancel walk-forward" })).toBeNull();
  });

  it("offers no Cancel walk-forward for a job that has already ended", async () => {
    await runWalkForward(makeClient());
    expect(within(panel()).queryByRole("button", { name: "Cancel walk-forward" })).toBeNull();
    expect(within(panel()).getByRole("button", { name: "Run walk-forward" })).not.toBeNull();
  });

  it("says when the in-sample and out-of-sample windows differ in length, and not when they match", async () => {
    await runWalkForward(makeClient());
    expect(screen.getByTestId("research-walk-forward-length-note").textContent).toBe(
      "In-sample and out-of-sample windows differ in length (6 vs 4 bars), so their figures are not like for like.",
    );
    cleanup();
    const even = wireWalkForward() as { walk_forward: Wire };
    (even.walk_forward.plan as Wire).in_sample_bars = 4;
    await runWalkForward(makeClient({ getWalkForward: vi.fn().mockResolvedValue(walkForwardOf(even)) }));
    expect(screen.queryByTestId("research-walk-forward-length-note")).toBeNull();
  });

  it("says why a cancelled walk-forward still holds every fold and the aggregate", async () => {
    const note =
      "The cancel arrived after every fold had run, so it stopped nothing: every fold and the aggregate are on record.";
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "wf-1", state: "cancelled" }),
      getWalkForward: vi.fn().mockResolvedValue(walkForwardOf(wireWalkForward("cancelled", { note }))),
    });
    await runWalkForward(client);
    expect(screen.getByTestId("research-walk-forward-cancel-note").textContent).toBe(note);
    expect(screen.getByTestId("research-walk-forward-summary").textContent).toBe(
      "Walk-forward cancelled: 2 of 2 folds scored out-of-sample; 6 of 6 trials on record.",
    );
    expect(screen.getByTestId("research-walk-forward-aggregate-gap").textContent).toBe("0.94%");
  });

  it("shows no note for a walk-forward whose state and record agree", async () => {
    await runWalkForward(makeClient());
    expect(screen.queryByTestId("research-walk-forward-cancel-note")).toBeNull();
  });

  it("can retry a read of the walk-forward that failed", async () => {
    const getWalkForward = vi
      .fn()
      .mockRejectedValueOnce(new Error("request failed: 500"))
      .mockResolvedValue(walkForwardOf(wireWalkForward()));
    await renderSetup(makeClient({ getWalkForward }));
    fireEvent.click(within(panel()).getByTestId("research-walk-forward-disclosure-toggle"));
    setFolds("6", "4");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run walk-forward" }));
    expect((await screen.findByTestId("research-walk-forward-read-error")).textContent).toBe(
      "Reading the walk-forward failed (request failed: 500). Use Load walk-forward to try again.",
    );
    fireEvent.click(within(panel()).getByRole("button", { name: "Load walk-forward" }));
    await screen.findByTestId("research-walk-forward-result");
  });
});

describe("Research walk-forward client", () => {
  it("reads a well-formed body and refuses a malformed one whole", () => {
    const walkForward = walkForwardOf(wireWalkForward());
    expect(walkForward.folds).toHaveLength(2);
    expect(walkForward.folds[0].chosen?.trial_id).toBe("f01-t03");
    expect(walkForward.folds[0].in_sample_value).toBe(1.889);
    expect(walkForward.folds[0].out_of_sample_result.value).toBe(-0.25);
    expect(walkForward.folds[0].gap).toBe("2.139");
    expect(walkForward.folds[0].trials_recorded).toBe(3);
    expect(walkForward.aggregate).toEqual({
      folds: 2,
      folds_scored: 2,
      folds_paired: 2,
      in_sample_mean: "1.1945",
      out_of_sample_mean: "0.25",
      gap_mean: "0.9445",
    });
    expect(walkForward.out_of_sample_label).toBe("walk-forward out-of-sample (simulated)");
    expect(walkForward.note).toBeNull();
    // A server from before notes existed sends none: no note, not a malformed walk-forward.
    const older = JSON.parse(JSON.stringify(wireWalkForward())) as { walk_forward: Wire };
    delete older.walk_forward.note;
    expect(readResearchWalkForward(older)?.note).toBeNull();

    const body = wireWalkForward() as { walk_forward: Wire };
    const fold = (w: Wire, n: number): Wire => (w.folds as Wire[])[n];
    const malformed: Array<(w: Wire) => void> = [
      (w) => (w.folds = []),
      (w) => ((w.plan as Wire).fold_count = 3),
      (w) => (w.trial_count = 7),
      (w) => (fold(w, 1).fold = 3),
      // An out-of-sample window that shares a bar with its in-sample window.
      (w) => ((fold(w, 0).out_of_sample as Wire).from_ms = at(5)),
      (w) => ((fold(w, 0).in_sample as Wire).bars = 0),
      (w) => ((fold(w, 0).gap as Wire).total_return_pct = 2.139),
      (w) => ((fold(w, 0).gap as Wire).total_return_pct = "2.1e3"),
      (w) => ((fold(w, 0).out_of_sample_result as Wire).metrics = null),
      (w) => ((fold(w, 0).sweep as Wire).trial_count = 4),
      (w) => (((w.aggregate as Wire).metrics as Wire).total_return_pct = { folds: 2, in_sample_mean: 1.19 }),
      (w) => ((w.selection as Wire).direction = "sideways"),
      (w) => (w.stopped = { code: "x" }),
      (w) => ((w.out_of_sample as Wire).label = null),
      (w) => (w.note = 7),
    ];
    for (const breakIt of malformed) {
      const copy = JSON.parse(JSON.stringify(body)) as { walk_forward: Wire };
      breakIt(copy.walk_forward);
      expect(readResearchWalkForward(copy)).toBeNull();
    }
    // A run id that is not a sha256 reads unavailable, never shown as one.
    const odd = JSON.parse(JSON.stringify(body)) as { walk_forward: Wire };
    (fold(odd.walk_forward, 0).out_of_sample_result as Wire).run_id = "../etc";
    expect(readResearchWalkForward(odd)?.folds[0].out_of_sample_result.run_id).toBeNull();
  });

  it("posts one research.walk_forward job and reads its folds", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url === "/api/v1/research/jobs") {
        return new Response(JSON.stringify({ id: "wf-1", state: "running" }), { status: 200 });
      }
      return new Response(JSON.stringify(wireWalkForward()), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = createHttpClient();
    const summary = await client.submitWalkForward!({
      selectionMetric: "total_return_pct",
      datasetPath: "fixtures/synthetic.csv",
      inSampleBars: 6,
      outOfSampleBars: 4,
      feeBps: 10,
      slippageBps: 20,
      revisionId: "rev-wf",
      fromMs: T0,
      toMs: at(14),
    });
    expect(summary).toEqual({ id: "wf-1", state: "running" });
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({
      kind: "research.walk_forward",
      correlation_id: "research-ui",
      dataset_csv: "fixtures/synthetic.csv",
      selection_metric: "total_return_pct",
      in_sample_bars: 6,
      out_of_sample_bars: 4,
      fee_bps: 10,
      slippage_bps: 20,
      revision_id: "rev-wf",
      from_ms: T0,
      to_ms: at(14),
    });
    const walkForward = await client.getWalkForward!("wf 1");
    expect(calls[1].url).toBe("/api/v1/jobs/wf%201/walk-forward");
    expect(walkForward?.folds).toHaveLength(2);
  });

  it("turns a 400 refusal into the server's fixed words", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({ schema_version: "1", code: "holdout_overlap", message: "Fold 4 overlaps the holdout." }),
            { status: 400 },
          ),
      ),
    );
    const client = createHttpClient();
    const attempt = client.submitWalkForward!({
      selectionMetric: "total_return_pct",
      datasetPath: "x.csv",
      inSampleBars: 6,
      outOfSampleBars: 4,
      revisionId: "rev",
    });
    await expect(attempt).rejects.toBeInstanceOf(WalkForwardRefused);
    await expect(attempt).rejects.toMatchObject({ code: "holdout_overlap", message: "Fold 4 overlaps the holdout." });
  });
});
