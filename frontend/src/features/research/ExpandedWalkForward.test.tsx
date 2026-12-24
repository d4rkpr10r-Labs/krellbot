import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { createHttpClient, readResearchWalkForward, type WalkForwardRunRequest } from "./client";

/**
 * The opt-in expanded walk-forward (ADR 0710): up to 16 folds and 256 trials
 * a fold, and nothing else changes. The option says plainly that it takes much
 * longer and that more trials raise the chance of a lucky winner. Left off,
 * the request is the default one, byte for byte.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in for
 * the loopback research API, and the client tests stub fetch. Every figure
 * below is a synthetic backtest fixture, never market data.
 */

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Wire = Record<string, unknown>;

const T0 = 1_772_409_600_000;
const HOUR_MS = 3_600_000;
const at = (bar: number): number => T0 + bar * HOUR_MS;
const RUN = (n: number): string => n.toString(16).padStart(64, "0");
const SELECTION = {
  metric: "total_return_pct",
  direction: "higher",
  cost_scenario: 0,
  rule: "The best trial has the best value of the selection metric among the trials at the first cost scenario.",
};

function metrics(totalReturn: number): Wire {
  return {
    total_return_pct: totalReturn,
    cagr_pct: null,
    max_drawdown_pct: 0.5,
    return_to_dd: null,
    per_year: {},
    trade_count: 1,
    exposure_pct: 30,
    buy_and_hold: {},
  };
}

const id = (fold: number, n: number): string =>
  `f${String(fold).padStart(2, "0")}-t${String(n).padStart(2, "0")}`;

function trial(fold: number, n: number): Wire {
  return {
    trial_id: id(fold, n),
    index: n - 1,
    parameters: { "risk.max_account_pct": n },
    grid_position: [n - 1],
    cost_scenario: 0,
    fee_bps: 10,
    slippage_bps: 20,
    pack_sha256: "e".repeat(64),
    config_sha256: "f".repeat(64),
    state: "succeeded",
    code: null,
    message: null,
    run_id: RUN(fold * 1000 + n),
    run: { run_id: RUN(fold * 1000 + n), state: "succeeded" },
    metrics: metrics(n / 10),
    label: "development",
  };
}

function fold(number: number, trials: number): Wire {
  const best = {
    trial_id: id(number, trials),
    parameters: { "risk.max_account_pct": trials },
    cost_scenario: 0,
    state: "succeeded",
    code: null,
    metric_value: trials / 10,
    run_id: RUN(number * 1000 + trials),
  };
  return {
    fold: number,
    in_sample: { from_ms: at(number - 1), to_ms: at(number + 4), bars: 6 },
    out_of_sample: { from_ms: at(number + 5), to_ms: at(number + 5), bars: 1 },
    chosen: best,
    in_sample_metrics: metrics(trials / 10),
    out_of_sample_result: {
      status: "scored",
      code: null,
      message: null,
      run_id: RUN(number),
      run: { run_id: RUN(number), state: "succeeded" },
      metrics: metrics(0.1),
      coverage: null,
      label: "development",
      kind: "walk_forward_out_of_sample",
      words: "walk-forward out-of-sample (simulated)",
    },
    gap: { total_return_pct: "0", cagr_pct: null, max_drawdown_pct: "0", return_to_dd: null },
    sweep: {
      basis: "backtest",
      labels: ["simulated"],
      selection: SELECTION,
      parameters: [
        { path: "risk.max_account_pct", type: "integer", values: Array.from({ length: trials }, (_, i) => i + 1) },
      ],
      cost_scenarios: [{ index: 0, fee_bps: 10, slippage_bps: 20 }],
      complete: true,
      trial_count: trials,
      best,
      neighbours: [],
      best_by_cost_scenario: [],
      holdout: null,
      coverage: null,
      trials: Array.from({ length: trials }, (_, i) => trial(number, i + 1)),
      ledger: [],
      note: null,
    },
  };
}

function wire(folds: number, trials: number, profile?: string): Wire {
  return {
    schema_version: "1",
    job_id: "wf-1",
    state: "succeeded",
    walk_forward: {
      ...(profile === undefined ? {} : { profile }),
      basis: "backtest",
      labels: ["simulated"],
      out_of_sample: {
        kind: "walk_forward_out_of_sample",
        label: "walk-forward out-of-sample (simulated)",
        note: "Walk-forward out-of-sample figures are simulated backtests. They are never market performance.",
      },
      plan: {
        in_sample_bars: 6,
        out_of_sample_bars: 1,
        step_bars: 1,
        window_bars: 6 + folds,
        fold_count: folds,
        unused_bars: 0,
        unused_from_ms: null,
        unused_to_ms: null,
        rule: "Folds roll forward.",
      },
      selection: SELECTION,
      trial_count: folds * trials,
      complete: true,
      stopped: null,
      folds: Array.from({ length: folds }, (_, i) => fold(i + 1, trials)),
      aggregate: null,
      gap_rule: "The gap is the chosen trial's in-sample value less its out-of-sample value.",
      ledger: [],
      note: null,
    },
  };
}

function client(): ResearchClient {
  return {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getResult: vi.fn(),
    getResultDownload: vi.fn(),
    getJob: vi.fn().mockResolvedValue({ id: "wf", state: "succeeded" }),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitWalkForward: vi.fn().mockResolvedValue({ id: "wf", state: "running" }),
    getWalkForward: vi.fn().mockResolvedValue(null),
  };
}

async function openPanel(research: ResearchClient): Promise<void> {
  render(<ResearchView client={research} revisionId="rev" />);
  await waitFor(() => expect(research.getPackMarkets).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "synthetic.csv" } });
  fireEvent.click(screen.getByTestId("research-walk-forward-disclosure-toggle"));
  fireEvent.change(screen.getByLabelText("In-sample bars"), { target: { value: "8" } });
  fireEvent.change(screen.getByLabelText("Out-of-sample bars"), { target: { value: "2" } });
}

async function sentBody(request: WalkForwardRunRequest): Promise<Wire> {
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "wf", state: "running" })));
  vi.stubGlobal("fetch", fetcher);
  await createHttpClient().submitWalkForward!(request);
  return JSON.parse(fetcher.mock.calls[0][1].body) as Wire;
}

describe("the expanded walk-forward option", () => {
  it("says it takes much longer and that more trials raise the chance of a lucky winner", async () => {
    const research = client();
    await openPanel(research);
    const option = screen.getByTestId("research-walk-forward-expanded") as HTMLInputElement;
    expect(option.checked).toBe(false);
    const note = screen.getByTestId("research-walk-forward-expanded-note");
    expect(option.getAttribute("aria-describedby")).toBe(note.id);
    expect(note.textContent).toBe(
      "Allows up to 16 folds and 256 trials a fold. It takes much longer, and it still stops at 15 minutes. " +
        "More trials raise the chance that the best one won by luck.",
    );
    // The figures are still named simulated backtests, never market performance.
    expect(screen.getByTestId("research-walk-forward-basis-note").textContent).toBe(
      "Backtest, simulated: never market performance, and never a holdout confirmation.",
    );
    expect(screen.queryByLabelText("Fee and slippage pairs in basis points")).toBeNull();
  });

  it("names only the limits that apply, ticked or not", async () => {
    const research = client();
    await openPanel(research);
    const note = screen.getByTestId("research-walk-forward-limits-note");
    expect(note.textContent).toContain("At most 8 folds, 64 trials a fold and 15 minutes in all.");
    expect(note.textContent).not.toContain("16 folds");
    fireEvent.click(screen.getByTestId("research-walk-forward-expanded"));
    expect(note.textContent).toContain("At most 16 folds, 256 trials a fold and 15 minutes in all.");
    expect(note.textContent).not.toContain("8 folds");
    expect(note.textContent).not.toContain("64 trials");
    fireEvent.click(screen.getByTestId("research-walk-forward-expanded"));
    expect(note.textContent).toContain("At most 8 folds, 64 trials a fold and 15 minutes in all.");
  });

  it("turned off after pairs were typed, sends the default request with no profile and no cost list", async () => {
    const research = client();
    await openPanel(research);
    fireEvent.click(screen.getByTestId("research-walk-forward-expanded"));
    fireEvent.change(screen.getByLabelText("Fee and slippage pairs in basis points"), {
      target: { value: "10/5, 10/10, 20/5, 20/10" },
    });
    fireEvent.click(screen.getByTestId("research-walk-forward-expanded"));
    expect(screen.queryByLabelText("Fee and slippage pairs in basis points")).toBeNull();
    fireEvent.click(screen.getByTestId("research-walk-forward-run"));
    await waitFor(() => expect(research.submitWalkForward).toHaveBeenCalledOnce());
    const request = vi.mocked(research.submitWalkForward!).mock.calls[0][0];
    expect(request).not.toHaveProperty("profile");
    expect(request).not.toHaveProperty("costScenarios");
    const body = await sentBody(request);
    expect(Object.keys(body).sort()).toEqual(
      ["correlation_id", "dataset_csv", "in_sample_bars", "kind", "out_of_sample_bars", "pair", "revision_id", "selection_metric", "venue"],
    );
  });

  it("left off, sends the default request with no profile and no cost list", async () => {
    const research = client();
    await openPanel(research);
    fireEvent.click(screen.getByTestId("research-walk-forward-run"));
    await waitFor(() => expect(research.submitWalkForward).toHaveBeenCalledOnce());
    const request = vi.mocked(research.submitWalkForward!).mock.calls[0][0];
    expect(request).not.toHaveProperty("profile");
    expect(request).not.toHaveProperty("costScenarios");
    const body = await sentBody(request);
    expect(Object.keys(body).sort()).toEqual(
      ["correlation_id", "dataset_csv", "in_sample_bars", "kind", "out_of_sample_bars", "pair", "revision_id", "selection_metric", "venue"],
    );
  });

  it("checked, refuses repeated pairs and sends the profile with the declared cost pairs", async () => {
    const research = client();
    await openPanel(research);
    fireEvent.click(screen.getByTestId("research-walk-forward-expanded"));
    const costs = screen.getByLabelText("Fee and slippage pairs in basis points");
    for (const bad of ["10/5,10/5", "10/05", "1001/0", "1/1,2/2,3/3,4/4,5/5,6/6,7/7,8/8,9/9,10/10"]) {
      fireEvent.change(costs, { target: { value: bad } });
      fireEvent.click(screen.getByTestId("research-walk-forward-run"));
      expect(screen.getByTestId("research-walk-forward-error").textContent).toBe(
        "Enter up to 9 different fee/slippage pairs from 0 to 1000, separated by commas, such as 10/5, 20/10.",
      );
    }
    expect(research.submitWalkForward).not.toHaveBeenCalled();
    fireEvent.change(costs, { target: { value: "10/5, 10/10,20/5 ,20/10" } });
    fireEvent.click(screen.getByTestId("research-walk-forward-run"));
    await waitFor(() => expect(research.submitWalkForward).toHaveBeenCalledOnce());
    const request = vi.mocked(research.submitWalkForward!).mock.calls[0][0];
    expect(request.profile).toBe("expanded_v1");
    const body = await sentBody(request);
    expect(body.profile).toBe("expanded_v1");
    expect(body.cost_scenarios).toEqual([
      { fee_bps: 10, slippage_bps: 5 },
      { fee_bps: 10, slippage_bps: 10 },
      { fee_bps: 20, slippage_bps: 5 },
      { fee_bps: 20, slippage_bps: 10 },
    ]);
    expect(body).not.toHaveProperty("fee_bps");
    expect(body).not.toHaveProperty("slippage_bps");
  });
});

describe("reading an expanded walk-forward", () => {
  it("reads 16 folds and 256 trials a fold only under the expanded profile", () => {
    expect(readResearchWalkForward(wire(16, 2, "expanded_v1"))?.folds).toHaveLength(16);
    expect(readResearchWalkForward(wire(1, 256, "expanded_v1"))?.folds[0].trial_count).toBe(256);
    expect(readResearchWalkForward(wire(8, 2))?.folds).toHaveLength(8);
    // Without the profile the default caps stand; no other profile reads.
    expect(readResearchWalkForward(wire(9, 2))).toBeNull();
    expect(readResearchWalkForward(wire(1, 65))).toBeNull();
    expect(readResearchWalkForward(wire(17, 2, "expanded_v1"))).toBeNull();
    expect(readResearchWalkForward(wire(1, 257, "expanded_v1"))).toBeNull();
    expect(readResearchWalkForward(wire(2, 2, "expanded_v2"))).toBeNull();
  });
});
