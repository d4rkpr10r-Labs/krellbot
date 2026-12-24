import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readResearchSweep, type ResearchSweep } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";
import recorded from "./bayesianSearchAnswers.json";

/**
 * Bayesian search (ADR 0712): a research.sweep may run only a budget of its
 * declared variants, chosen one at a time from development results, and
 * never scores the locked holdout. The panel offers it as a labelled option
 * that says so; the result lists each proposal's figures; the reader refuses
 * any record that contradicts how the search runs.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. Every
 * sweep below is a real answer of the server, recorded in
 * bayesianSearchAnswers.json for a search that ends in each way one can
 * (tests/test_bayesian_search_recorded_answers.py checks the file against
 * the server). They come from a synthetic fixture (3 x 3 grid, budget 3, two
 * cost scenarios): simulated backtest figures, never market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

type Wire = Record<string, any>;

const ANSWERS = recorded as unknown as Record<string, Wire>;
const NAMES = Object.keys(ANSWERS);
const HOLDOUT_WORDS: string = ANSWERS.complete.sweep.holdout.message;

/** A recorded answer, changed by ``change``. */
function answer(name: string, change: (sweep: Wire) => void = () => undefined): Wire {
  const wire = structuredClone(ANSWERS[name]);
  change(wire.sweep);
  return wire;
}

function read(name = "complete", change?: (sweep: Wire) => void): ResearchSweep | null {
  return readResearchSweep(answer(name, change));
}

function sweepOf(name = "complete"): ResearchSweep {
  const sweep = read(name);
  if (sweep === null) {
    throw new Error(`recorded answer ${name} did not read`);
  }
  return sweep;
}

function priorScores(sweep: { optimizer?: { proposals: Array<{ prior_scores: number }> } } | null): number[] | null {
  return sweep?.optimizer?.proposals.map((step) => step.prior_scores) ?? null;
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
      "Bayesian search: 3 of 3 variants proposed (budget 3, 9 declared)",
    );
    const items = within(record).getByTestId("research-sweep-proposals").querySelectorAll("li");
    expect(Array.from(items, (item) => item.textContent)).toEqual([
      "Proposal 1, trial t01: from 0 earlier development scores, estimate 0.000000000000, uncertainty 1.000000000000, upper bound 1.5000000000000.",
      "Proposal 2, trial t03: from 1 earlier development score, estimate 0.000000000000, uncertainty 0.998064339480, upper bound 1.4970965092200.",
      "Proposal 3, trial t05: from 2 earlier development scores, estimate 0.395778364116, uncertainty 0.862369989980, upper bound 1.6893333490860.",
    ]);
    const note = within(record).getByTestId("research-sweep-search-note").textContent ?? "";
    expect(note).toContain("Variants the search did not propose never ran, and one of them could score better.");
    expect(note).toContain("so it is optimistic. The locked holdout was not scored.");
    expect(within(result).getByTestId("research-sweep-holdout-words").textContent).toBe(HOLDOUT_WORDS);
    expect(HOLDOUT_WORDS).toContain("it never scores a locked holdout and records no reveal");
    expect(within(result).getByTestId("research-sweep-selection").textContent).toContain(
      "A tie goes to the earliest trial. Only the variants the search proposed were ranked.",
    );
    // Nothing on the result claims a better or optimal strategy.
    expect(result.textContent ?? "").not.toMatch(/better strategy|optimal|outperform|improve/i);
  });

  it("tells a step the grid never declared from one the search never proposed", async () => {
    // Best at stop 50, account 100: account 50 is declared but was not proposed; nothing is above either.
    const client = makeClient();
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    await screen.findByTestId("research-sweep-result");
    const words = (path: string, side: string) =>
      screen.getByTestId(`research-sweep-neighbour-${path}-${side}`).textContent;
    expect(words("risk.max_account_pct", "lower")).toBe("not proposed by the search");
    expect(words("risk.max_account_pct", "higher")).toBe("none declared");
    expect(words("risk.stop.pct", "higher")).toBe("none declared");
  });

  it.each<[string, RegExp]>([
    ["lock_set_mid_search", /^Krellbot cannot tell which bars every trial of this sweep scored/],
    ["lock_set_mid_search_cancelled", /^The holdout locked for sma-cross on kraken SUIUSD 1h covers bars a trial of this sweep already scored: it was locked while the sweep ran\./],
    ["lock_store_unreadable", /^Krellbot cannot read the holdout lock file/],
  ])("warns in the full sweep's words when the %s answer refuses the holdout", async (name, words) => {
    const client = makeClient(sweepOf(name));
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    const shown = within(result).getByTestId("research-sweep-holdout-words").textContent ?? "";
    expect(shown).toBe(ANSWERS[name].sweep.holdout.message);
    expect(shown).toMatch(words);
    expect(within(result).getByTestId("research-sweep-holdout-details").textContent).toContain(
      ANSWERS[name].sweep.holdout.code,
    );
    expect(result.textContent ?? "").not.toContain(HOLDOUT_WORDS);
  });
});

describe("Bayesian search: the reader", () => {
  it.each(NAMES)("reads the server's %s answer", (name) => {
    const sweep = read(name);
    expect(sweep).not.toBeNull();
    expect(priorScores(sweep)).toEqual(priorScores(ANSWERS[name].sweep));
    expect(sweep?.trials.map((t) => t.trial_id)).toEqual(ANSWERS[name].sweep.trials.map((t: Wire) => t.trial_id));
  });

  it("counts as informing the next proposal only a first-scenario trial that succeeded with a score", () => {
    // Every trial succeeded without a cagr_pct: none informs.
    expect(priorScores(read("null_metric"))).toEqual([0, 0, 0]);
    // Proposal 1's first trial failed; proposal 2's scored.
    expect(priorScores(read("failing_trial"))).toEqual([0, 0, 1]);
    // Every trial was refused by the lock it met.
    expect(priorScores(read("window_reaches_lock"))).toEqual([0, 0, 0]);
    // Proposals 2 and 3 were refused by a lock set while the search ran.
    expect(priorScores(read("lock_set_mid_search"))).toEqual([0, 1, 1]);
    for (const [name, step] of [
      ["null_metric", 1],
      ["null_metric", 2],
      ["failing_trial", 1],
      ["window_reaches_lock", 2],
      ["lock_set_mid_search", 2],
    ] as const) {
      expect(read(name, (s) => (s.optimizer.proposals[step].prior_scores += 1))).toBeNull();
    }
  });

  it("reads a search stopped between proposals without a proposal it never made", () => {
    const sweep = read("time_limit_between_proposals");
    expect(sweep?.state).toBe("failed");
    expect(sweep?.optimizer?.proposals.map((step) => step.trial_id)).toEqual(["t01"]);
    expect(sweep?.trials.map((t) => t.state)).toEqual(["succeeded", "succeeded"]);
    expect(read("cancelled_before_first_proposal")?.trials).toEqual([]);
  });

  it("reads none of a full sweep's trials as missing: an empty sweep is only a search's", () => {
    expect(read("interrupted_before_first_proposal")?.trials).toEqual([]);
    expect(read("interrupted_before_first_proposal", (s) => delete s.optimizer)).toBeNull();
  });

  it.each<[string, (s: Wire) => void]>([
    ["another model", (s) => (s.optimizer.model = "gp_ucb_v2")],
    ["a budget of 0", (s) => (s.optimizer.budget = 0)],
    ["a budget of 65", (s) => (s.optimizer.budget = 65)],
    ["a budget in text", (s) => (s.optimizer.budget = "3")],
    ["candidates other than the declared grid", (s) => (s.optimizer.candidates = 8)],
    ["more proposals than the budget", (s) => (s.optimizer.budget = 2)],
    ["a complete search short of its budget", (s) => (s.optimizer.budget = 4)],
    ["trials that are not every proposal at every scenario", (s) => {
      s.trials = s.trials.slice(0, 5);
      s.trial_count = 5;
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
      for (const t of s.trials.slice(4)) t.parameters = { ...s.trials[2].parameters };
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
      Object.assign(s.trials[5], { state: "cancelled", code: "cancelled", metrics: null, run: null, run_id: null });
    }],
    ["a confirmation trial", (s) => (s.trials[4].label = "confirmation — holdout revealed 1 time")],
    ["a best the search never ran", (s) => (s.best = { ...s.best, trial_id: "t09" })],
    ["a neighbour the search never ran", (s) => (s.neighbours[0].lower = { ...s.neighbours[0].lower, trial_id: "t11" })],
    ["a scored holdout", (s) => {
      Object.assign(s.holdout, { status: "scored", code: null, trial_id: "t03", metrics: { total_return_pct: 2 } });
    }],
    ["a recorded reveal", (s) => (s.holdout.reveal = { count: 1, revealed_at: "2026-12-01T00:00:00Z" })],
    ["a holdout run", (s) => (s.holdout.run = { run_id: "9".repeat(64), state: "succeeded" })],
    ["another holdout code", (s) => (s.holdout.code = "no_best_trial")],
    ["the development entry as a refusal", (s) => (s.holdout.status = "refused")],
    ["a holdout entry without words", (s) => (s.holdout.message = null)],
  ])("refuses the complete answer with %s", (_name, change) => {
    expect(read("complete", change)).toBeNull();
  });

  it.each<[string, string, (s: Wire) => void]>([
    // The server refuses an entry only once a trial has succeeded.
    ["a refusal where no trial succeeded", "window_reaches_lock", (s) => {
      s.holdout = structuredClone(ANSWERS.lock_set_mid_search.sweep.holdout);
    }],
    ["a refusal for a search that ran nothing", "cancelled_before_first_proposal", (s) => {
      s.holdout = structuredClone(ANSWERS.lock_set_mid_search.sweep.holdout);
    }],
    ["another refusal code", "lock_set_mid_search", (s) => (s.holdout.code = "holdout_overlap")],
    ["the lock-change refusal", "lock_set_mid_search", (s) => (s.holdout.code = "holdout_lock_changed")],
    ["a refusal code as not scored", "lock_set_mid_search", (s) => (s.holdout.status = "not_scored")],
    ["a no-lock entry", "lock_set_mid_search", (s) => Object.assign(s.holdout, { status: "no_lock", code: "holdout_not_locked" })],
    ["a refusal naming the best trial, as a full sweep's does", "lock_set_mid_search", (s) => (s.holdout.trial_id = "t01")],
    ["a refusal without words", "lock_set_mid_search_cancelled", (s) => (s.holdout.message = null)],
    ["a refusal with a reveal", "lock_store_unreadable", (s) => (s.holdout.reveal = { count: 1, revealed_at: "2026-12-01T00:00:00Z" })],
    ["a refusal with a window", "failing_trial", (s) => (s.holdout.window = { from_ms: 1, to_ms: 2 })],
  ])("refuses %s (%s answer)", (_name, name, change) => {
    expect(read(name)).not.toBeNull();
    expect(read(name, change)).toBeNull();
  });
});
