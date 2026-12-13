import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { readResearchSweep } from "./client";

afterEach(cleanup);

const first = {
  trial_id: "t01", index: 0, parameters: { stop: 3 }, cost_scenario: 0,
  fee_bps: 10, slippage_bps: 5, state: "succeeded", metrics: { total_return_pct: 1 },
  code: null, message: null, label: "development", run: { request: {} },
};
const second = { ...first, index: 1, trial_id: "t02", parameters: { stop: 9 } };
const proposal = { trial_id: "t01", prior_scores: 0, mean: "0", spread: "1", upper_bound: "1.5" };
const next = { ...proposal, trial_id: "t02", prior_scores: 1 };
const optimizer = { model: "gp_ucb_v1", budget: 2, candidates: 2, proposals: [proposal, next] };
const holdout = {
  status: "not_scored", code: "optimizer_development_only", message: "Development only.",
  trial_id: null, window: null, metrics: null, run: null, run_id: null, label: null, reveal: null,
};
const sweep = {
  basis: "backtest", labels: ["simulated"],
  parameters: [{ path: "stop", type: "number", values: [3, 9] }],
  selection: { metric: "total_return_pct", direction: "higher", cost_scenario: 0, rule: "declaration" },
  cost_scenarios: [{ index: 0, fee_bps: 10, slippage_bps: 5 }],
  complete: true, trial_count: 2, trials: [first, second], best: null,
  neighbours: [], best_by_cost_scenario: [], holdout, optimizer,
};
const read = (changes: object = {}) => readResearchSweep({ state: "succeeded", sweep: { ...sweep, ...changes } });

it.each([
  ["reported reveal", { holdout: { ...holdout, reveal: { recorded: true } } }],
  ["holdout metrics", { holdout: { ...holdout, metrics: { total_return_pct: 5 } } }],
  ["holdout run", { holdout: { ...holdout, run: { state: "succeeded" } } }],
  ["confirmation label", { trials: [{ ...first, label: "confirmation" }, second] }],
  ["confirmation request", { trials: [{ ...first, run: { request: { confirmation: true } } }, second] }],
  ["nested reveal", { trials: [{ ...first, run: { holdout_reveal: { recorded: true } } }, second] }],
  ["different cost", { trials: [{ ...first, fee_bps: 27 }, second] }],
  ["wrong scenario", { trials: [{ ...first, cost_scenario: 1 }, second] }],
  ["stale prior count", { optimizer: { ...optimizer, proposals: [proposal, { ...next, prior_scores: 0 }] } }],
  ["negative uncertainty", { optimizer: { ...optimizer, proposals: [proposal, { ...next, spread: "-1" }] } }],
  ["duplicate identifier", { trials: [first, { ...second, trial_id: "t01" }],
    optimizer: { ...optimizer, proposals: [proposal, { ...next, trial_id: "t01" }] } }],
])("rejects a contradictory Bayesian result with %s", (_, changes) => {
  expect(read()).not.toBeNull();
  expect(read(changes)).toBeNull();
});

it.each([
  ["absent optimizer", read({ optimizer: undefined })],
  ["wrong budget", read({ optimizer: { ...optimizer, budget: 6 } })],
  ["missing holdout status", read({ holdout: null })],
  ["unreadable evidence", null],
])("checks the submitted Bayesian budget on %s, including retry after the controls change", async (_, result) => {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getResult: vi.fn(), getResultDownload: vi.fn(),
    getJob: vi.fn().mockResolvedValue({ id: "sweep", state: "succeeded" }),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitSweep: vi.fn().mockResolvedValue({ id: "sweep", state: "running" }),
    getSweep: vi.fn().mockResolvedValueOnce(result).mockResolvedValueOnce(read()),
  };
  render(<ResearchView client={client} revisionId="rev" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "synthetic.csv" } });
  fireEvent.click(screen.getByTestId("research-sweep-disclosure-toggle"));
  fireEvent.click(screen.getByLabelText("Bayesian search"));
  fireEvent.change(screen.getByLabelText("Variant budget"), { target: { value: "2" } });
  fireEvent.click(screen.getByTestId("research-sweep-run"));
  const alert = await screen.findByTestId("research-sweep-read-error");
  expect(alert.textContent).toMatch(/Bayesian.*holdout/);
  expect(screen.queryByTestId("research-sweep-result")).toBeNull();
  fireEvent.change(screen.getByLabelText("Variant budget"), { target: { value: "6" } });
  fireEvent.click(screen.getByRole("button", { name: "Load sweep" }));
  await screen.findByText(/2 of 2 variants proposed/);
  expect(client.getSweep).toHaveBeenCalledTimes(2);
  expect(client.submitSweep).toHaveBeenCalledTimes(1);
});
