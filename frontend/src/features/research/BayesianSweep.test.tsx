import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { createHttpClient, readResearchSweep } from "./client";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("sends a bounded Bayesian budget and discloses that the lock is never scored", async () => {
  const client: ResearchClient = {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getResult: vi.fn(),
    getResultDownload: vi.fn(),
    getJob: vi.fn().mockResolvedValue({ id: "wf", state: "succeeded" }),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitSweep: vi.fn().mockResolvedValue({ id: "wf", state: "running" }),
    getSweep: vi.fn().mockResolvedValue(null),
  };
  render(<ResearchView client={client} revisionId="rev" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "synthetic.csv" } });
  fireEvent.click(screen.getByTestId("research-sweep-disclosure-toggle"));
  fireEvent.click(screen.getByLabelText("Bayesian search"));
  expect(screen.getByText(/never scores a holdout/i)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Variant budget"), { target: { value: "65" } });
  fireEvent.click(screen.getByTestId("research-sweep-run"));
  expect(client.submitSweep).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Variant budget"), { target: { value: "4" } });
  fireEvent.click(screen.getByTestId("research-sweep-run"));
  await waitFor(() => expect(client.submitSweep).toHaveBeenCalledOnce());
  const request = vi.mocked(client.submitSweep!).mock.calls[0][0];
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "wf", state: "running" })));
  vi.stubGlobal("fetch", fetcher);
  await createHttpClient().submitSweep!(request);
  expect(JSON.parse(fetcher.mock.calls[0][1].body).optimizer).toEqual({ model: "gp_ucb_v1", budget: 4 });
});

it("binds posterior summaries to the proposal order and refuses an optimizer claiming a reveal", () => {
  const trial = {
    trial_id: "t08",
    index: 0,
    parameters: { n: 4 },
    cost_scenario: 0,
    fee_bps: 10,
    slippage_bps: 5,
    state: "succeeded",
    metrics: { total_return_pct: 1 },
    code: null,
    message: null,
    label: "development",
    run: null,
  };
  const proposal = { trial_id: "t08", prior_scores: 0, mean: "0", spread: "1", upper_bound: "1.5" };
  const sweep = {
    basis: "backtest",
    labels: ["simulated"],
    parameters: [],
    selection: { metric: "total_return_pct", direction: "higher", cost_scenario: 0, rule: "declaration" },
    cost_scenarios: [{ index: 0, fee_bps: 10, slippage_bps: 5 }],
    complete: true,
    trial_count: 1,
    trials: [trial],
    best: null,
    neighbours: [],
    best_by_cost_scenario: [],
    holdout: null,
    optimizer: { model: "gp_ucb_v1", candidates: 8, budget: 1, proposals: [proposal] },
  };
  const read = (value: unknown) => readResearchSweep({ state: "succeeded", sweep: value });
  expect(read(sweep)?.optimizer?.proposals[0].trial_id).toBe("t08");
  expect(
    read({ ...sweep, optimizer: { ...sweep.optimizer, proposals: [{ ...proposal, trial_id: "t09" }] } }),
  ).toBeNull();
  expect(
    read({
      ...sweep,
      holdout: {
        status: "scored",
        code: null,
        message: null,
        trial_id: "t08",
        window: null,
        label: "confirmation",
        metrics: { total_return_pct: 2 },
      },
    }),
  ).toBeNull();
});
