import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readResearchSweep } from "./client";
import recorded from "./bayesianSearchAnswers.json";
import atOwnCosts from "./bayesianSearchCostAnswers.json";

/**
 * A Bayesian search's result is shown only when it agrees with itself
 * (ADR 0712). BayesianSweep.test.tsx pins how the reader checks the search's
 * record, figures and holdout entry; these tests pin what it checks of the
 * trials and views beyond that: each trial is listed, and its run ran, at
 * its own cost scenario's costs, names a trial id no other trial names, and
 * keeps a run record that never asked to confirm or recorded a reveal; the
 * best is chosen at the first cost scenario, the one whose scores steer the
 * search, with its neighbours at its scenario; and each cost scenario's best
 * is at that scenario, beside that scenario's own costs.
 *
 * Every answer is the server's own: bayesianSearchAnswers.json for each way a
 * search ends, at two explicit cost scenarios, and bayesianSearchCostAnswers.json
 * for a search at the setup's own costs (none at all, and a fee alone), each
 * checked against the server by a test in tests/. They come from a synthetic
 * fixture: simulated backtest figures, never market data. The client test
 * stubs fetch in place of the loopback research API.
 */

afterEach(() => {
  vi.unstubAllGlobals();
});

type Wire = Record<string, any>;

const ANSWERS = { ...(recorded as unknown as Record<string, Wire>), ...(atOwnCosts as unknown as Record<string, Wire>) };
const NAMES = Object.keys(ANSWERS);
const REVEAL = { recorded: true, count: 1, revealed_at: "2026-12-01T00:00:00Z", tf: "1h" };

function answer(name: string, change: (sweep: Wire) => void = () => undefined): Wire {
  const wire = structuredClone(ANSWERS[name]);
  change(wire.sweep);
  return wire;
}

function read(name: string, change?: (sweep: Wire) => void) {
  return readResearchSweep(answer(name, change));
}

describe("Bayesian search: the trials agree with the search", () => {
  it.each(NAMES)("reads the server's %s answer, whose trials all do", (name) => {
    expect(read(name)).not.toBeNull();
  });

  it("reads a search at the setup's own costs, which names them in its one scenario and every trial", () => {
    expect(read("default_costs")?.cost_scenarios).toEqual([{ index: 0, fee_bps: null, slippage_bps: null }]);
    expect(read("default_costs")?.trials.map((t) => [t.fee_bps, t.slippage_bps])).toEqual(Array(3).fill([null, null]));
    expect(read("fee_only")?.trials.map((t) => [t.fee_bps, t.slippage_bps])).toEqual(Array(3).fill([10, null]));
    // Where the scenario names no cost, a run names the engine's default it ran at.
    const ran = (name: string) => ANSWERS[name].sweep.trials.map((t: Wire) => [t.run.inputs.fee_bps, t.run.inputs.slippage_bps]);
    expect(ran("default_costs")).toEqual(Array(3).fill([40, 5]));
    expect(ran("fee_only")).toEqual(Array(3).fill([10, 5]));
  });

  it("reads trial run records saved without a request echo", () => {
    const sweep = read("complete", (s) => {
      for (const trial of s.trials) delete trial.run.request;
    });
    expect(sweep?.trials).toHaveLength(6);
  });

  it.each<[string, string, (s: Wire) => void]>([
    ["a trial at another fee than its cost scenario", "complete", (s) => (s.trials[3].fee_bps = 50)],
    ["a trial at another slippage than its cost scenario", "time_limit_between_proposals", (s) => {
      s.trials[1].slippage_bps = 5;
    }],
    ["a trial at no fee where its cost scenario names one", "complete", (s) => (s.trials[0].fee_bps = null)],
    ["a trial at a fee where its cost scenario names none", "default_costs", (s) => (s.trials[2].fee_bps = 10)],
    ["a trial at a slippage where its cost scenario names none", "fee_only", (s) => (s.trials[1].slippage_bps = 20)],
    ["one trial id listed twice in a proposal", "complete", (s) => (s.trials[1].trial_id = "t01")],
    ["one trial id listed in two proposals", "complete", (s) => (s.trials[5].trial_id = "t05")],
    ["one trial id listed twice in a stopped search", "time_limit_between_proposals", (s) => {
      s.trials[1].trial_id = "t01";
    }],
    ["a development trial whose run asked to confirm", "complete", (s) => (s.trials[2].run.request.confirmation = true)],
    ["a cancelled development trial whose run asked to confirm", "cancelled_mid_proposal", (s) => {
      s.trials[3].run.request.confirmation = true;
    }],
    ["a development trial whose run recorded a reveal", "complete", (s) => (s.trials[4].run.holdout_reveal = REVEAL)],
    ["a development trial whose run carries a reveal record", "running", (s) => {
      s.trials[0].run.holdout_reveal = { recorded: false, count: null, revealed_at: null, tf: null };
    }],
    ["a best chosen at another cost scenario than the first", "complete", (s) => (s.selection.cost_scenario = 1)],
    ["a run at another fee than its cost scenario names", "complete", (s) => (s.trials[0].run.inputs.fee_bps = 25)],
    ["a run at another slippage than its cost scenario names", "complete", (s) => {
      s.trials[3].run.inputs.slippage_bps = 5;
    }],
    ["a cancelled trial's run at another fee than its cost scenario names", "cancelled_mid_proposal", (s) => {
      s.trials[2].run.inputs.fee_bps = 40;
    }],
    ["a run at another fee than a fee-only scenario names", "fee_only", (s) => (s.trials[1].run.inputs.fee_bps = 40)],
    ["a best at the second cost scenario", "complete", (s) => {
      s.best = structuredClone(s.best_by_cost_scenario[1].best);
      s.neighbours = [];
    }],
    ["a neighbour at another cost scenario than the best", "complete", (s) => {
      s.neighbours[0].lower = { ...s.neighbours[0].lower, trial_id: "t06", cost_scenario: 1 };
    }],
    ["a neighbour beside no best", "complete", (s) => {
      s.best = null;
      s.best_by_cost_scenario[0].best = null;
    }],
    ["a cost scenario's best listed at other costs than the scenario", "complete", (s) => {
      s.best_by_cost_scenario[1].fee_bps = 5;
    }],
    ["a cost scenario's best at another scenario", "complete", (s) => {
      s.best_by_cost_scenario[1].best = structuredClone(s.best_by_cost_scenario[0].best);
    }],
    ["a best listed for a cost scenario the search does not have", "default_costs", (s) => {
      s.best_by_cost_scenario.push({ index: 1, fee_bps: 0, slippage_bps: 0, best: null });
    }],
  ])("refuses %s (%s answer)", (_name, name, change) => {
    expect(read(name)).not.toBeNull();
    expect(read(name, change)).toBeNull();
  });

  it("serves no result over the wire for a search whose trials contradict it", async () => {
    const contradicted = answer("complete", (s) => (s.trials[3].fee_bps = 50));
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(ANSWERS.complete)))
      .mockResolvedValueOnce(new Response(JSON.stringify(contradicted)));
    vi.stubGlobal("fetch", fetcher);
    const client = createHttpClient();
    expect((await client.getSweep!("search-1"))?.optimizer?.budget).toBe(3);
    expect(await client.getSweep!("search-1")).toBeNull();
    expect(fetcher.mock.calls.map((call) => [call[0], call[1].method])).toEqual([
      ["/api/v1/jobs/search-1/sweep", "GET"],
      ["/api/v1/jobs/search-1/sweep", "GET"],
    ]);
  });
});
