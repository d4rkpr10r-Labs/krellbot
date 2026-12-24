import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readResearchSweep, type ResearchSweep } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Bayesian search (ADR 0712): a research.sweep may run only a budget of its
 * declared variants, chosen one at a time from development results, and
 * never scores the locked holdout. The panel offers it as a labelled option
 * that says so; the result lists each proposal's figures; the reader refuses
 * any record that contradicts how the search runs.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. The search
 * record below is the server's own output for a synthetic fixture (3 x 3
 * grid, budget 4, two cost scenarios): simulated backtest figures, never
 * market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

type Wire = Record<string, any>;

const RUN = (n: number): string => n.toString(16).padStart(64, "0");
const HOLDOUT_WORDS =
  "Bayesian search chose its variants from development results, so it never scores a locked holdout " +
  "and records no reveal. A trial whose window reaches a locked holdout is refused before it runs.";

/** Each proposal's variant and its first-scenario and second-scenario total return. */
const PROPOSED: Array<[number, number, number, number]> = [
  [2, 25, 0.0171, 0.2413],
  [50, 100, 1.889, 2.8099],
  [5, 100, 1.889, 2.8099],
  [50, 50, 0.9496, 1.4062],
];

function ref(trialId: string, stop: number, account: number, value: number, scenario = 0): Wire {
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

function trial(index: number): Wire {
  const [stop, account, first, second] = PROPOSED[Math.floor(index / 2)];
  const scenario = index % 2;
  const id = `t${String(index + 1).padStart(2, "0")}`;
  return {
    trial_id: id,
    index,
    parameters: { "risk.stop.pct": stop, "risk.max_account_pct": account },
    grid_position: [0, 0],
    cost_scenario: scenario,
    fee_bps: scenario === 0 ? 10 : 0,
    slippage_bps: scenario === 0 ? 20 : 0,
    pack_sha256: "e".repeat(64),
    config_sha256: "f".repeat(64),
    state: "succeeded",
    code: null,
    message: null,
    run_id: RUN(index + 1),
    run: { run_id: RUN(index + 1), state: "succeeded" },
    metrics: { total_return_pct: scenario === 0 ? first : second },
    label: "development",
  };
}

function wireSearch(): Wire {
  return {
    schema_version: "1",
    job_id: "search-1",
    state: "succeeded",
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
        { path: "risk.stop.pct", type: "number", values: [2, 5, 50] },
        { path: "risk.max_account_pct", type: "integer", values: [25, 50, 100] },
      ],
      cost_scenarios: [
        { index: 0, fee_bps: 10, slippage_bps: 20 },
        { index: 1, fee_bps: 0, slippage_bps: 0 },
      ],
      complete: true,
      trial_count: 8,
      best: ref("t03", 50, 100, 1.889),
      neighbours: [
        { path: "risk.stop.pct", best_value: 50, lower: { ...ref("t05", 5, 100, 1.889), value: 5 }, higher: null },
        {
          path: "risk.max_account_pct",
          best_value: 100,
          lower: { ...ref("t07", 50, 50, 0.9496), value: 50 },
          higher: null,
        },
      ],
      best_by_cost_scenario: [
        { index: 0, fee_bps: 10, slippage_bps: 20, best: ref("t03", 50, 100, 1.889) },
        { index: 1, fee_bps: 0, slippage_bps: 0, best: ref("t04", 50, 100, 2.8099, 1) },
      ],
      holdout: {
        status: "not_scored",
        code: "optimizer_development_only",
        message: HOLDOUT_WORDS,
        trial_id: null,
        window: null,
        run_id: null,
        run: null,
        metrics: null,
        reveal: null,
        label: null,
      },
      coverage: null,
      trials: Array.from({ length: 8 }, (_, index) => trial(index)),
      ledger: [],
      note: null,
      optimizer: {
        model: "gp_ucb_v1",
        budget: 4,
        candidates: 9,
        proposals: [
          { trial_id: "t01", prior_scores: 0, mean: "0.000000000000", spread: "1.000000000000", upper_bound: "1.5000000000000" },
          { trial_id: "t03", prior_scores: 1, mean: "0.000000000000", spread: "0.998064339480", upper_bound: "1.4970965092200" },
          { trial_id: "t05", prior_scores: 2, mean: "0.395778364116", spread: "0.862369989980", upper_bound: "1.6893333490860" },
          { trial_id: "t07", prior_scores: 3, mean: "0.390713266996", spread: "0.862339281717", upper_bound: "1.6842221895715" },
        ],
      },
    },
  };
}

function read(change: (sweep: Wire) => void = () => undefined): ResearchSweep | null {
  const wire = structuredClone(wireSearch());
  change(wire.sweep);
  return readResearchSweep(wire);
}

function sweepOf(change?: (sweep: Wire) => void): ResearchSweep {
  const sweep = read(change);
  if (sweep === null) {
    throw new Error("fixture search did not read");
  }
  return sweep;
}

function makeClient(sweep: ResearchSweep | null = sweepOf()): ResearchClient {
  const stored: StoredResult = { legacy_receipt: {}, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-single", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "search-1", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitSweep: vi.fn().mockResolvedValue({ id: "search-1", state: "running" }),
    getSweep: vi.fn().mockResolvedValue(sweep),
  };
}

function panel(): HTMLElement {
  return screen.getByTestId("research-sweep");
}

async function openPanel(client: ResearchClient): Promise<void> {
  render(<ResearchView client={client} revisionId="rev-search" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "fixtures/synthetic.csv" } });
  fireEvent.click(within(panel()).getByTestId("research-sweep-disclosure-toggle"));
}

function searchToggle(): HTMLInputElement {
  return within(panel()).getByRole("checkbox", { name: /^Bayesian search/ }) as HTMLInputElement;
}

function described(control: HTMLElement): string {
  const id = control.getAttribute("aria-describedby");
  expect(id).toBeTruthy();
  return document.getElementById(id as string)?.textContent ?? "";
}

describe("Bayesian search: the panel option", () => {
  it("is a labelled, focusable option that says it adapts to development results and never scores the holdout", async () => {
    const client = makeClient();
    await openPanel(client);
    const toggle = searchToggle();
    expect(toggle.checked).toBe(false);
    toggle.focus();
    expect(document.activeElement).toBe(toggle);
    const note = described(toggle);
    expect(note).toContain("chosen one at a time from the development results so far");
    expect(note).toContain("best trial is optimistic and is not shown to be a better strategy");
    expect(note).toContain("The locked holdout is never scored and no reveal is recorded.");
    // The full sweep's words until the option is chosen; no budget field until then.
    expect(within(panel()).getByText(/a locked holdout is then scored once/)).toBeTruthy();
    expect(within(panel()).queryByLabelText("Variant budget")).toBeNull();

    fireEvent.click(toggle);
    expect(within(panel()).queryByText(/a locked holdout is then scored once/)).toBeNull();
    expect(within(panel()).getByText(/Declared holdout bounds are locked, but the search never scores the holdout\./)).toBeTruthy();
    const budget = within(panel()).getByLabelText("Variant budget") as HTMLInputElement;
    expect(budget.getAttribute("inputmode")).toBe("numeric");
    expect(described(budget)).toBe("From 1 to 64 variants. A grid with fewer variants runs each of them once.");
  });

  it("refuses a budget outside 1 to 64 in place and sends a whole one with the sweep", async () => {
    const client = makeClient();
    await openPanel(client);
    fireEvent.click(searchToggle());
    const budget = within(panel()).getByLabelText("Variant budget");
    for (const value of ["65", "0", "", "4.5", "-3", "1e1", "four"]) {
      fireEvent.change(budget, { target: { value } });
      fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
      expect(within(panel()).getByTestId("research-sweep-error").textContent).toBe(
        "Choose a variant budget from 1 to 64.",
      );
    }
    expect(client.submitSweep).not.toHaveBeenCalled();

    fireEvent.change(budget, { target: { value: " 4 " } });
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    expect(client.submitSweep).toHaveBeenCalledTimes(1);
    const request = vi.mocked(client.submitSweep!).mock.calls[0][0];
    expect(request.optimizer).toEqual({ model: "gp_ucb_v1", budget: 4 });

    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "search-1", state: "running" })));
    vi.stubGlobal("fetch", fetcher);
    await createHttpClient().submitSweep!(request);
    const body = JSON.parse(fetcher.mock.calls[0][1].body);
    expect(body.kind).toBe("research.sweep");
    expect(body.optimizer).toEqual({ model: "gp_ucb_v1", budget: 4 });
  });

  it("sends no optimizer when the option is off, and a walk-forward never sends one", async () => {
    const client = makeClient();
    await openPanel(client);
    fireEvent.click(searchToggle());
    fireEvent.click(searchToggle());
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    expect("optimizer" in vi.mocked(client.submitSweep!).mock.calls[0][0]).toBe(false);

    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "wf-1", state: "running" })));
    vi.stubGlobal("fetch", fetcher);
    const smuggled = { selectionMetric: "total_return_pct", datasetPath: "d.csv", inSampleBars: 6, outOfSampleBars: 4 };
    await createHttpClient().submitWalkForward!({
      ...smuggled,
      ...({ optimizer: { model: "gp_ucb_v1", budget: 4 } } as object),
    });
    expect("optimizer" in JSON.parse(fetcher.mock.calls[0][1].body)).toBe(false);
  });
});

describe("Bayesian search: the result", () => {
  it("lists each proposal's figures and says what they cannot show", async () => {
    const client = makeClient();
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    const record = within(result).getByTestId("research-sweep-search");
    expect(record.tagName).toBe("DETAILS");
    expect(record.querySelector("summary")?.textContent).toBe(
      "Bayesian search: 4 of 4 variants proposed (budget 4, 9 declared)",
    );
    const items = within(record).getByTestId("research-sweep-proposals").querySelectorAll("li");
    expect(Array.from(items, (item) => item.textContent)).toEqual([
      "Proposal 1, trial t01: from 0 earlier development scores, estimate 0.000000000000, uncertainty 1.000000000000, upper bound 1.5000000000000.",
      "Proposal 2, trial t03: from 1 earlier development score, estimate 0.000000000000, uncertainty 0.998064339480, upper bound 1.4970965092200.",
      "Proposal 3, trial t05: from 2 earlier development scores, estimate 0.395778364116, uncertainty 0.862369989980, upper bound 1.6893333490860.",
      "Proposal 4, trial t07: from 3 earlier development scores, estimate 0.390713266996, uncertainty 0.862339281717, upper bound 1.6842221895715.",
    ]);
    const note = within(record).getByTestId("research-sweep-search-note").textContent ?? "";
    expect(note).toContain("Variants the search did not propose never ran, and one of them could score better.");
    expect(note).toContain("so it is optimistic. The locked holdout was not scored.");
    expect(within(result).getByTestId("research-sweep-holdout-words").textContent).toBe(HOLDOUT_WORDS);
    expect(within(result).getByTestId("research-sweep-selection").textContent).toContain(
      "A tie goes to the earliest trial. Only the variants the search proposed were ranked.",
    );
    // Nothing on the result claims a better or optimal strategy.
    expect(result.textContent ?? "").not.toMatch(/better strategy|optimal|outperform|improve/i);
  });

  it("tells a step the grid never declared from one the search never proposed", async () => {
    // Best at stop 5, account 100: stop 2 and account 50 are declared but were not proposed.
    const sweep = sweepOf((s) => {
      s.best = ref("t05", 5, 100, 1.889);
      s.neighbours = [
        { path: "risk.stop.pct", best_value: 5, lower: null, higher: { ...ref("t03", 50, 100, 1.889), value: 50 } },
        { path: "risk.max_account_pct", best_value: 100, lower: null, higher: null },
      ];
    });
    const client = makeClient(sweep);
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    const words = (path: string, side: string) =>
      screen.getByTestId(`research-sweep-neighbour-${path}-${side}`).textContent;
    expect(words("risk.stop.pct", "lower")).toBe("not proposed by the search");
    expect(words("risk.max_account_pct", "lower")).toBe("not proposed by the search");
    expect(words("risk.max_account_pct", "higher")).toBe("none declared");
  });
});

describe("Bayesian search: the reader refuses a record that contradicts the search", () => {
  it("reads the server's own record", () => {
    const sweep = read();
    expect(sweep?.optimizer?.proposals.map((step) => step.trial_id)).toEqual(["t01", "t03", "t05", "t07"]);
    expect(sweep?.optimizer?.candidates).toBe(9);
  });

  it.each<[string, (s: Wire) => void]>([
    ["another model", (s) => (s.optimizer.model = "gp_ucb_v2")],
    ["a budget of 0", (s) => (s.optimizer.budget = 0)],
    ["a budget of 65", (s) => (s.optimizer.budget = 65)],
    ["a budget in text", (s) => (s.optimizer.budget = "4")],
    ["candidates other than the declared grid", (s) => (s.optimizer.candidates = 8)],
    ["more proposals than the budget", (s) => (s.optimizer.budget = 3)],
    ["a complete search short of its budget", (s) => (s.optimizer.budget = 5)],
    ["trials that are not every proposal at every scenario", (s) => {
      s.trials = s.trials.slice(0, 7);
      s.trial_count = 7;
    }],
    ["a proposal naming another trial", (s) => (s.optimizer.proposals[1].trial_id = "t04")],
    ["a prior-score count off by one", (s) => (s.optimizer.proposals[2].prior_scores = 1)],
    ["a figure off the fixed scale", (s) => (s.optimizer.proposals[0].mean = "0")],
    ["a bound off the fixed scale", (s) => (s.optimizer.proposals[0].upper_bound = "1.500000000000")],
    ["a figure as a number", (s) => (s.optimizer.proposals[2].mean = 0.395778364116)],
    ["a bound that is not mean + 1.5 x spread", (s) => (s.optimizer.proposals[2].upper_bound = "1.6893333490861")],
    ["a spread above 1", (s) => {
      s.optimizer.proposals[2].spread = "1.000000000001";
      s.optimizer.proposals[2].upper_bound = "1.8957783641175";
    }],
    ["a negative spread", (s) => {
      s.optimizer.proposals[2].spread = "-0.100000000000";
      s.optimizer.proposals[2].upper_bound = "0.2457783641160";
    }],
    ["a negative zero", (s) => (s.optimizer.proposals[1].mean = "-0.000000000000")],
    ["a first proposal that is not the flat prior", (s) => {
      s.optimizer.proposals[0].mean = "0.100000000000";
      s.optimizer.proposals[0].upper_bound = "1.6000000000000";
    }],
    ["a variant proposed twice", (s) => {
      for (const t of s.trials.slice(6)) t.parameters = { "risk.stop.pct": 5, "risk.max_account_pct": 100 };
    }],
    ["a proposal's trials at different variants", (s) => (s.trials[1].parameters = { "risk.stop.pct": 5, "risk.max_account_pct": 25 })],
    ["a proposal's trials out of scenario order", (s) => {
      s.trials[2].cost_scenario = 1;
      s.trials[3].cost_scenario = 0;
    }],
    ["an earlier proposal with a trial that never ran", (s) => {
      Object.assign(s.trials[3], { state: "not_run", metrics: null, run: null, run_id: null });
    }],
    ["a complete search with a cancelled trial", (s) => {
      Object.assign(s.trials[7], { state: "cancelled", code: "cancelled", metrics: null, run: null, run_id: null });
    }],
    ["a scored holdout", (s) => {
      Object.assign(s.holdout, { status: "scored", code: null, trial_id: "t03", metrics: { total_return_pct: 2 } });
    }],
    ["a recorded reveal", (s) => (s.holdout.reveal = { count: 1, revealed_at: "2026-12-01T00:00:00Z" })],
    ["a holdout run", (s) => (s.holdout.run = { run_id: RUN(99), state: "succeeded" })],
    ["another holdout code", (s) => (s.holdout.code = "no_best_trial")],
    ["a confirmation trial", (s) => (s.trials[4].label = "confirmation — holdout revealed 1 time")],
    ["a best the search never ran", (s) => (s.best = ref("t09", 2, 50, 3))],
    ["a neighbour the search never ran", (s) => (s.neighbours[0].lower = { ...ref("t11", 5, 100, 1.889), value: 5 })],
  ])("refuses %s", (_name, change) => {
    expect(read(change)).toBeNull();
  });

  it("reads a search cut short, and one interrupted before its first proposal", () => {
    // Interrupted with the last proposal saved but not run.
    const interrupted = read((s) => {
      s.complete = false;
      for (const t of s.trials.slice(6)) Object.assign(t, { state: "not_run", metrics: null, run: null, run_id: null, label: null });
      s.holdout = null;
      s.best = null;
      s.neighbours = [];
      s.best_by_cost_scenario = s.best_by_cost_scenario.map((row: Wire) => ({ ...row, best: null }));
    });
    expect(interrupted?.optimizer?.proposals).toHaveLength(4);
    // Cancelled before the third proposal: two proposals, four trials.
    const cancelled = read((s) => {
      s.complete = false;
      s.trials = s.trials.slice(0, 4);
      s.trial_count = 4;
      s.optimizer.proposals = s.optimizer.proposals.slice(0, 2);
      s.neighbours = [];
    });
    expect(cancelled?.optimizer?.proposals).toHaveLength(2);
    const empty = read((s) => {
      Object.assign(s, { complete: false, trials: [], trial_count: 0, best: null, neighbours: [], holdout: null });
      s.optimizer.proposals = [];
      s.best_by_cost_scenario = s.best_by_cost_scenario.map((row: Wire) => ({ ...row, best: null }));
    });
    expect(empty?.trials).toEqual([]);
    // A full sweep always lists its trials: none is still unreadable.
    expect(
      read((s) => {
        Object.assign(s, { complete: false, trials: [], trial_count: 0, best: null, neighbours: [], holdout: null });
        delete s.optimizer;
        s.best_by_cost_scenario = s.best_by_cost_scenario.map((row: Wire) => ({ ...row, best: null }));
      }),
    ).toBeNull();
  });
});
