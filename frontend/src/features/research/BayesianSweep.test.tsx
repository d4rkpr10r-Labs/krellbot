import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient, readResearchSweep, type ResearchSweep } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";
import recorded from "./bayesianSearchAnswers.json";

/**
 * Bayesian search (ADR 0712): a research.sweep may run only a budget of its
 * declared variants, chosen one at a time from development results, and
 * never scores a holdout. The panel offers it as a labelled option that says
 * so; the result lists each proposal's figures, says beside its best that
 * the best is optimistic, and says only what is true of the lock; the reader
 * refuses any record that contradicts how the search runs.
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
// A lock past the window, which no trial's bars reached.
const HOLDOUT_WORDS: string = ANSWERS.complete.sweep.holdout.message;
// No lock at all.
const NO_LOCK_WORDS: string = ANSWERS.no_lock.sweep.holdout.message;
const CAVEAT =
  "Each best here was picked from the same development results that steered the search, so it is optimistic.";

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
    // True whether or not a lock exists.
    expect(note).toContain("No holdout is scored and no reveal is recorded.");
    expect(note).not.toContain("locked holdout");
    // The full sweep's words until the option is chosen; no budget field until then.
    expect(within(panel()).getByText(/a locked holdout is then scored once/)).toBeTruthy();
    expect(within(panel()).queryByLabelText("Variant budget")).toBeNull();

    fireEvent.click(toggle);
    expect(within(panel()).queryByText(/a locked holdout is then scored once/)).toBeNull();
    // A declared lock is written only when a trial succeeds.
    expect(
      within(panel()).getByText(/Declared holdout bounds are locked once a trial succeeds, but the search never scores a holdout\./),
    ).toBeTruthy();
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
    expect(note).toContain("The search scored no holdout.");
    expect(within(result).getByTestId("research-sweep-holdout-words").textContent).toBe(HOLDOUT_WORDS);
    expect(HOLDOUT_WORDS).toBe(
      "A holdout is locked for this strategy on this market. Bayesian search chose its variants from development " +
        "results, so it never scores the holdout and records no reveal. When the search ended, the lock covered " +
        "no bars scored by a trial that succeeded.",
    );
    expect(within(result).getByTestId("research-sweep-selection").textContent).toContain(
      "A tie goes to the earliest trial. Only the variants the search proposed were ranked.",
    );
    // Nothing on the result claims a better or optimal strategy.
    expect(result.textContent ?? "").not.toMatch(/better strategy|optimal|outperform|improve/i);
  });

  it("says beside the best, outside the closed record, that the best is optimistic", async () => {
    const client = makeClient();
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    const record = within(result).getByTestId("research-sweep-search") as HTMLDetailsElement;
    expect(record.open).toBe(false);
    const caveat = within(result).getByTestId("research-sweep-search-caveat");
    expect(caveat.textContent).toBe(CAVEAT);
    expect(record.contains(caveat)).toBe(false);
    // A left-rule callout, right after the best line.
    expect(caveat.tagName).toBe("P");
    expect(caveat.className).toBe("kbot-research__sweep-note");
    expect(caveat.previousElementSibling).toBe(within(result).getByTestId("research-sweep-best-line"));
    expect(within(result).getByTestId("research-sweep-best").textContent).toMatch(/^t03 · /);
  });

  it("keeps the caveat when only another cost scenario has a best", async () => {
    // Every first-scenario trial failed, say: no best, but a best under the second scenario.
    const sweep = read("complete", (s) => {
      s.best = null;
      s.neighbours = [];
      s.best_by_cost_scenario[0].best = null;
    });
    expect(sweep?.best_by_cost_scenario[1].best?.trial_id).toBe("t04");
    const client = makeClient(sweep);
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    expect(within(result).getByTestId("research-sweep-search-caveat").textContent).toBe(CAVEAT);
  });

  it("shows no search caveat on a full sweep's best", async () => {
    // The same answer without the search: every variant ran, so no result steered which ones did.
    const sweep = { ...sweepOf("complete"), optimizer: undefined };
    expect(sweep.best?.trial_id).toBe("t03");
    const client = makeClient(sweep);
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    expect(within(result).getByTestId("research-sweep-best").textContent).toMatch(/^t03 · /);
    expect(within(result).queryByTestId("research-sweep-search-caveat")).toBeNull();
  });

  it.each(["null_metric", "time_limit_between_proposals", "cancelled_before_first_proposal"])(
    "shows no caveat when the %s answer has no best to qualify",
    async (name) => {
      const sweep = sweepOf(name);
      expect([sweep.best, ...sweep.best_by_cost_scenario.map((row) => row.best)].every((ref) => ref === null)).toBe(
        true,
      );
      const client = makeClient(sweep);
      await openPanel(client);
      fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
      const result = await screen.findByTestId("research-sweep-result");
      expect(within(result).queryByTestId("research-sweep-search-caveat")).toBeNull();
    },
  );

  it.each<[string, string]>([
    ["no_lock", "No holdout is locked"],
    ["declared_bounds_never_locked", "No holdout is locked"],
    ["window_reaches_lock", "A holdout is locked"],
    ["cancelled_before_first_proposal", "A holdout is locked"],
  ])("says only what is true of the lock in the %s answer", async (name, start) => {
    const client = makeClient(sweepOf(name));
    await openPanel(client);
    fireEvent.click(within(panel()).getByRole("button", { name: "Run sweep" }));
    const result = await screen.findByTestId("research-sweep-result");
    const shown = within(result).getByTestId("research-sweep-holdout-words").textContent ?? "";
    expect(shown).toBe(ANSWERS[name].sweep.holdout.message);
    expect(shown.startsWith(start)).toBe(true);
    expect(shown).toBe(start === "No holdout is locked" ? NO_LOCK_WORDS : HOLDOUT_WORDS);
    expect(NO_LOCK_WORDS).toBe(
      "No holdout is locked for this strategy on this market. Bayesian search never scores a holdout and records " +
        "no reveal. Every trial here is in-sample.",
    );
    // Nowhere on the result is a lock assumed that may not exist.
    if (start === "No holdout is locked") {
      expect(result.textContent ?? "").not.toMatch(/locked holdout|A holdout is locked/);
    }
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

  it("reads a search with no holdout entry only while it has not finished", () => {
    // Running, interrupted by a restart, or stopped with its last save not written: the server's answers.
    for (const name of ["running", "interrupted", "interrupted_before_first_proposal", "final_save_failed"]) {
      expect(ANSWERS[name].sweep.holdout).toBeNull();
      expect(ANSWERS[name].sweep.complete).toBe(false);
      expect(read(name)).not.toBeNull();
    }
    expect(ANSWERS.final_save_failed.state).toBe("failed");
    // The entry is written in the save that finishes a search, so a finished one always has it.
    expect(read("complete", (s) => (s.holdout = null))).toBeNull();
    const stopped = answer("time_limit_between_proposals", (s) => (s.holdout = null));
    expect(readResearchSweep({ ...stopped, state: "failed" })).not.toBeNull();
    expect(readResearchSweep({ ...stopped, state: "cancelled" })).not.toBeNull();
    expect(readResearchSweep({ ...stopped, state: "succeeded" })).toBeNull();
  });

  it("reads a lock file it cannot read as refused whether or not a trial succeeded", () => {
    const sweep = read("lock_store_unreadable_before_the_search");
    expect(sweep?.trials.map((t) => [t.state, t.code])).toEqual(
      Array(6).fill(["failed", "holdout_locks_unreadable"]),
    );
    expect(sweep?.holdout?.code).toBe("holdout_locks_unreadable");
    expect(read("lock_store_unreadable")?.trials.some((t) => t.state === "succeeded")).toBe(true);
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
    ["a first proposal whose spread is not the prior's", (s) => {
      s.optimizer.proposals[0].spread = "0.900000000000";
      s.optimizer.proposals[0].upper_bound = "1.3500000000000";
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
    ["a higher neighbour the search never ran", (s) => {
      s.neighbours[0].higher = { ...s.neighbours[0].lower, trial_id: "t11", value: 100 };
    }],
    ["a best under a cost scenario the search never ran", (s) => {
      s.best_by_cost_scenario[1].best = { ...s.best_by_cost_scenario[1].best, trial_id: "t09" };
    }],
    ["a finished search with no holdout entry", (s) => (s.holdout = null)],
    ["a scored holdout", (s) => {
      Object.assign(s.holdout, { status: "scored", code: null, trial_id: "t03", metrics: { total_return_pct: 2 } });
    }],
    ["a recorded reveal", (s) => (s.holdout.reveal = { count: 1, revealed_at: "2026-12-01T00:00:00Z" })],
    ["a holdout run", (s) => (s.holdout.run = { run_id: "9".repeat(64), state: "succeeded" })],
    ["a holdout run id", (s) => (s.holdout.run_id = "9".repeat(64))],
    ["another holdout code", (s) => (s.holdout.code = "no_best_trial")],
    ["the development entry as a refusal", (s) => (s.holdout.status = "refused")],
    ["the development entry as no lock", (s) => (s.holdout.status = "no_lock")],
    ["a holdout entry without words", (s) => (s.holdout.message = null)],
    ["a development entry in other words", (s) => (s.holdout.message = "Bayesian search found the best strategy.")],
    ["the development entry in the no-lock words", (s) => (s.holdout.message = NO_LOCK_WORDS)],
  ])("refuses the complete answer with %s", (_name, change) => {
    expect(read("complete", change)).toBeNull();
  });

  it.each<[string, string, (s: Wire) => void]>([
    // Proposal 2 followed a failed trial: no score informed it either.
    ["a later proposal no score informed that is not the flat prior", "failing_trial", (s) => {
      s.optimizer.proposals[1].mean = "0.100000000000";
      s.optimizer.proposals[1].upper_bound = "1.6000000000000";
    }],
    ["a later proposal no score informed whose spread is not the prior's", "null_metric", (s) => {
      s.optimizer.proposals[2].spread = "0.900000000000";
      s.optimizer.proposals[2].upper_bound = "1.3500000000000";
    }],
    ["a no-lock entry in other words", "no_lock", (s) => (s.holdout.message = "No holdout is locked.")],
    ["a no-lock entry with the development code", "no_lock", (s) => (s.holdout.code = "optimizer_development_only")],
    ["the no-lock entry as not scored", "declared_bounds_never_locked", (s) => (s.holdout.status = "not_scored")],
    ["a no-lock entry in the development words", "no_lock", (s) => (s.holdout.message = HOLDOUT_WORDS)],
    ["a no-lock entry naming a trial", "no_lock", (s) => (s.holdout.trial_id = "t03")],
    ["an unreadable lock file without words", "lock_store_unreadable_before_the_search", (s) => {
      s.holdout.message = null;
    }],
    // The server refuses an entry for bars a trial scored only once a trial has succeeded.
    ["a refusal where no trial succeeded", "window_reaches_lock", (s) => {
      s.holdout = structuredClone(ANSWERS.lock_set_mid_search.sweep.holdout);
    }],
    ["a refusal for a search that ran nothing", "cancelled_before_first_proposal", (s) => {
      s.holdout = structuredClone(ANSWERS.lock_set_mid_search.sweep.holdout);
    }],
    ["another refusal code", "lock_set_mid_search", (s) => (s.holdout.code = "holdout_overlap")],
    ["the lock-change refusal", "lock_set_mid_search", (s) => (s.holdout.code = "holdout_lock_changed")],
    ["a refusal code as not scored", "lock_set_mid_search", (s) => (s.holdout.status = "not_scored")],
    ["a no-lock entry in a refusal's words", "lock_set_mid_search", (s) => {
      Object.assign(s.holdout, { status: "no_lock", code: "holdout_not_locked" });
    }],
    ["a refusal naming the best trial, as a full sweep's does", "lock_set_mid_search", (s) => (s.holdout.trial_id = "t01")],
    ["a refusal without words", "lock_set_mid_search_cancelled", (s) => (s.holdout.message = null)],
    ["a refusal with a reveal", "lock_store_unreadable", (s) => (s.holdout.reveal = { count: 1, revealed_at: "2026-12-01T00:00:00Z" })],
    ["a refusal with a window", "failing_trial", (s) => (s.holdout.window = { from_ms: 1, to_ms: 2 })],
  ])("refuses %s (%s answer)", (_name, name, change) => {
    expect(read(name)).not.toBeNull();
    expect(read(name, change)).toBeNull();
  });
});
