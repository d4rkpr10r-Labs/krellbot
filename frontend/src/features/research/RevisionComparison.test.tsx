import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createHttpClient,
  readRevisionComparison,
  type RevisionComparison as Comparison,
  type RevisionComparisonRead,
} from "./client";
import { RevisionComparison } from "./RevisionComparison";
import { ResearchView, type ResearchClient } from "./ResearchView";

/**
 * Saved revisions side by side (V-09): the open result and the other saved
 * revisions of its strategy run on its exact conditions, as the server
 * checked them. Synthetic backtest figures, never market performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const JOB = "job-open";
const revision = (n: number): string => n.toString(16).padStart(2, "0").repeat(32);

function comparison(columns = 5): Comparison {
  return {
    job_id: JOB,
    strategy_id: "synthetic-run-identity",
    conditions: {
      venue: "kraken",
      pair: "XXBTZUSD",
      tf: "1h",
      data_manifest_sha256: "d4".repeat(32),
      from_ms: 0,
      to_ms: 18000000,
      holdout_from_ms: null,
      holdout_to_ms: null,
      fee_bps: 10,
      slippage_bps: 20,
      slippage_mult: "1.0",
      engine_version: "1.4.0",
      first_bar_ms: 0,
      last_bar_ms: 18000000,
      bar_count: 6,
      starting_cash: "10000",
    },
    columns: Array.from({ length: columns }, (_, index) => ({
      job_id: index === 0 ? JOB : `job-${index}`,
      revision_id: revision(index + 1),
      saved_at: `2026-12-01T00:00:0${index}Z`,
      run_id: "a1".repeat(32),
      receipt_canonical_sha256: "b2".repeat(32),
      total_return_pct: `2.3${index}456789012345678`,
      max_drawdown_pct: index === 0 ? "0.0000001" : `1.${index}`,
      exposure_pct: index === 0 ? "-0.0" : `33.${index}`,
      trade_count: index,
      differences:
        index === 0 ? [] : [{ path: "risk.max_account_pct", value: `${100 - 20 * index}`, this_result: "100" }],
      differences_unlisted: 0,
    })),
    left_out: [],
    unlisted: 0,
  };
}

function loaded(value: Comparison): RevisionComparisonRead {
  return { status: "loaded", comparison: value };
}

async function compare(read: (jobId: string, signal?: AbortSignal) => Promise<RevisionComparisonRead>) {
  render(<RevisionComparison jobId={JOB} read={read} />);
  fireEvent.click(screen.getByRole("button", { name: "Compare saved revisions" }));
  await act(async () => {});
  return screen.getByTestId("research-revision-comparison");
}

const status = (): string => screen.getByTestId("research-revision-comparison-status").textContent ?? "";

const cellsOf = (table: HTMLElement, label: string): string[] =>
  within(within(table).getByRole("rowheader", { name: label }).closest("tr") as HTMLElement)
    .getAllByRole("cell")
    .map((cell) => cell.textContent ?? "");

describe("Saved revisions side by side", () => {
  it("reads nothing until asked, then shows five revisions with every digit in the server's order", async () => {
    const read = vi.fn(async (_jobId: string, _signal?: AbortSignal) => loaded(comparison()));
    render(<RevisionComparison jobId={JOB} read={read} />);
    expect(read).not.toHaveBeenCalled();
    expect(screen.queryByRole("table")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Compare saved revisions" }));
    await act(async () => {});

    expect(read).toHaveBeenCalledTimes(1);
    expect(read.mock.calls[0][0]).toBe(JOB);
    const table = screen.getByRole("table", { name: "5 revisions shown of 5" });
    // Each column is named by its revision and when it was saved, with spaces between, for a screen reader too.
    const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual([
      "Figure",
      `This result ${revision(1).slice(0, 12)} saved 2026-12-01 00:00:00 UTC`,
      ...[2, 3, 4, 5].map((n) => `Revision ${revision(n).slice(0, 12)} saved 2026-12-01 00:00:0${n - 1} UTC`),
    ]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      "Differs from this result in",
      "Total return (%)",
      "Max drawdown (%)",
      "Time in market (%)",
      "Trades",
    ]);
    expect(cellsOf(table, "Differs from this result in")).toEqual([
      "—",
      ...[80, 60, 40, 20].map((value) => `risk.max_account_pct: ${value} (this result: 100)`),
    ]);
    // Exact text as served, each column its own: no rounding, no exponent, the sign kept.
    expect(cellsOf(table, "Total return (%)")).toEqual([0, 1, 2, 3, 4].map((n) => `2.3${n}456789012345678`));
    expect(cellsOf(table, "Max drawdown (%)")).toEqual(["0.0000001", "1.1", "1.2", "1.3", "1.4"]);
    expect(cellsOf(table, "Time in market (%)")).toEqual(["-0.0", "33.1", "33.2", "33.3", "33.4"]);
    expect(cellsOf(table, "Trades")).toEqual(["0", "1", "2", "3", "4"]);
    expect(table.textContent).not.toMatch(/equity/i);
    // The table scrolls inside its own frame, reachable by keyboard and named for screen readers.
    const region = screen.getByRole("region", { name: "Revision comparison table, scrolls sideways" });
    expect(region.getAttribute("tabindex")).toBe("0");
    expect(region.contains(table)).toBe(true);
    const conditions = screen.getByTestId("research-revision-comparison-conditions");
    expect(conditions.textContent).toContain("Kraken · BTC/USD · 1h");
    expect(conditions.textContent).toContain("6 bars, 1970-01-01 00:00 to 1970-01-01 05:00");
    expect(conditions.textContent).toContain("Fee 10 bps · slippage 20 bps × 1.0");
    expect(conditions.textContent).toContain("10000");
    expect(status()).toBe("5 saved revisions side by side.");
    expect(screen.getByText(/Nothing is ranked/).textContent).toBe(
      "Backtest figures: simulated fills on historical bars, not market performance. Columns follow when each run " +
        "was made, newest first after this result; runs made in the same second keep one fixed order. Nothing is " +
        "ranked. The more revisions are tried on the same bars, the likelier one looks best by chance.",
    );
    expect(screen.getByRole("button", { name: "Compare again" })).toBeTruthy();
  });

  it("names where each revision differs from this result, field by field, within what was served", async () => {
    const value = comparison(5);
    value.columns[1].differences = [
      { path: "entry[1]", value: '"crosses_below"', this_result: '"crosses_above"' },
      { path: "exit[3]", value: '"volume"', this_result: null },
      { path: "extra", value: null, this_result: "null" },
    ];
    value.columns[1].differences_unlisted = 2;
    value.columns[2].differences = [{ path: "label" }];
    value.columns[2].differences_unlisted = 1;
    value.columns[3].differences = [];
    value.columns[3].differences_unlisted = 3;
    value.columns[4].differences = [];
    value.columns[4].saved_at = null;
    await compare(async () => loaded(value));
    const table = screen.getByRole("table", { name: "5 revisions shown of 5" });
    const cells = within(within(table).getByRole("rowheader", { name: "Differs from this result in" }).closest("tr") as HTMLElement)
      .getAllByRole("cell");
    expect(within(cells[1]).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      'entry[1]: "crosses_below" (this result: "crosses_above")',
      'exit[3]: "volume" (this result: not set)',
      "extra: not set (this result: null)",
      "and 2 more fields",
    ]);
    expect(within(cells[2]).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "label (values not shown)",
      "and 1 more field",
    ]);
    expect(cells[3].textContent).toBe("3 fields, not listed");
    expect(cells[4].textContent).toBe("No difference in strategy fields");
    expect(within(table).getAllByRole("columnheader")[5].textContent).toBe(
      `Revision ${revision(5).slice(0, 12)} saved time unknown`,
    );
  });

  it("keeps text-direction characters in a difference inside their own field", async () => {
    const value = comparison(2);
    value.columns[1].differences = [
      { path: "label", value: '"\u202Eabc"', this_result: '"Synthetic run identity"' },
      { path: "extra", value: null, this_result: '"\u2067x"' },
    ];
    await compare(async () => loaded(value));
    const items = within(screen.getByRole("table")).getAllByRole("listitem");
    // Each path and value is isolated, so a right-to-left override cannot reorder the words around it.
    expect(items.map((item) => Array.from(item.querySelectorAll("bdi"), (part) => part.textContent))).toEqual([
      ["label", '"\u202Eabc"', '"Synthetic run identity"'],
      ["extra", '"\u2067x"'],
    ]);
    expect(items.map((item) => item.textContent)).toEqual([
      'label: "\u202Eabc" (this result: "Synthetic run identity")',
      'extra: not set (this result: "\u2067x")',
    ]);
  });

  it("shows a window bound past the calendar's range as its raw value instead of failing", async () => {
    const value = comparison(2);
    value.conditions.from_ms = -9007199254740991;
    value.conditions.to_ms = 9007199254740991;
    value.conditions.holdout_from_ms = 8640000000000000;
    value.conditions.holdout_to_ms = 9007199254740991;
    await compare(async () => loaded(value));
    const conditions = screen.getByTestId("research-revision-comparison-conditions");
    expect(conditions.textContent).toContain(
      "-9007199254740991 ms since 1970-01-01 to 9007199254740991 ms since 1970-01-01",
    );
    expect(conditions.textContent).toContain("+275760-09-13 00:00 to 9007199254740991 ms since 1970-01-01");
    expect(screen.getByRole("table", { name: "2 revisions shown of 2" })).toBeTruthy();
  });

  it("hides and shows columns, and always shows this result", async () => {
    const section = await compare(async () => loaded(comparison()));
    const choices = within(section).getAllByRole("checkbox");
    expect(choices.map((box) => (box.closest("label") as HTMLElement).textContent)).toEqual(
      [2, 3, 4, 5].map((n) => `Revision ${revision(n).slice(0, 12)}, saved 2026-12-01 00:00:0${n - 1} UTC`),
    );
    fireEvent.click(choices[1]);
    fireEvent.click(choices[3]);
    const table = screen.getByRole("table", { name: "3 revisions shown of 5" });
    expect(within(table).getAllByRole("columnheader")).toHaveLength(4);
    expect(table.textContent).not.toContain(revision(3).slice(0, 12));
    expect(table.textContent).toContain(revision(1).slice(0, 12));
    fireEvent.click(choices[1]);
    expect(screen.getByRole("table", { name: "4 revisions shown of 5" })).toBeTruthy();
  });

  it("lists every left-out revision with a plain reason and counts the unlisted ones", async () => {
    const value = comparison(2);
    value.left_out = [
      { revision_id: revision(9), job_id: "job-9", reason: "other_starting_cash" },
      { revision_id: revision(8), job_id: "job-8", reason: "holdout_overlap" },
      { revision_id: revision(7), job_id: "job-7", reason: "costs_unavailable" },
      { revision_id: revision(6), job_id: "job-6", reason: "run_unverified" },
      { revision_id: "not-hex", job_id: "job-5", reason: "something_new" },
    ];
    value.unlisted = 3;
    await compare(async () => loaded(value));
    const items = within(screen.getByTestId("research-revision-comparison-left-out")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      `Revision ${revision(9).slice(0, 12)} It started with other cash.`,
      `Revision ${revision(8).slice(0, 12)} A locked holdout covers bars it scored, so its figures stay hidden.`,
      `Revision ${revision(7).slice(0, 12)} It has no readable costs record, so its starting cash cannot be ` +
        "checked. Runs made before costs were recorded have none: run it again to compare it.",
      `Revision ${revision(6).slice(0, 12)} Its stored run record or receipt is missing or does not check out.`,
      "Revision not-hex Left out (something_new).",
    ]);
    expect(screen.getByText("3 more saved revisions left out, not listed.")).toBeTruthy();
    expect(status()).toBe("2 saved revisions side by side, 8 left out.");
  });

  it("says so when no other saved revision ran on these conditions", async () => {
    await compare(async () => loaded(comparison(1)));
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(status()).toMatch(/^No other saved revision of this strategy has a run on exactly these conditions yet/);
  });

  it("never says no other revision ran on these conditions while one is left out", async () => {
    const value = comparison(1);
    // A run on exactly these conditions whose costs record is gone is left out, not missing.
    value.left_out = [
      { revision_id: revision(5), job_id: "job-5", reason: "costs_unavailable" },
      { revision_id: revision(6), job_id: "job-6", reason: "other_dataset" },
    ];
    value.unlisted = 1;
    await compare(async () => loaded(value));
    expect(screen.queryByRole("table")).toBeNull();
    expect(status()).toBe("No other saved revision can be shown beside this result: 3 left out.");
    expect(screen.getByText(/It ran on other data\./)).toBeTruthy();
  });

  it.each([
    [{ status: "busy" }, /^Another comparison is still being worked out\. Try again when it finishes\.$/],
    [{ status: "unreadable" }, /^The comparison came back in a form this screen cannot check/],
    [
      { status: "refused", reason: "holdout_locks_unreadable" },
      /^This result cannot be compared\. The holdout lock file cannot be read, so no revision can be compared\.$/,
    ],
  ] as Array<[RevisionComparisonRead, RegExp]>)("answers %o in plain words and offers to try again", async (answer, words) => {
    await compare(async () => answer);
    expect(status()).toMatch(words);
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Compare again" })).toBeTruthy();
  });

  it.each([
    [{ status: "missing" }, /^Krellbot no longer has this job/],
    [
      { status: "refused", reason: "holdout_overlap" },
      /^This result cannot be compared\. A locked holdout covers bars it scored, so it is not compared with other revisions\.$/,
    ],
    [{ status: "refused", reason: "costs_unavailable" }, /^This result cannot be compared\. It has no readable costs record/],
    [{ status: "refused", reason: "not_a_saved_revision" }, /^This result cannot be compared\. It ran from a strategy file/],
  ] as Array<[RevisionComparisonRead, RegExp]>)("answers %o in plain words and does not offer what would answer the same", async (answer, words) => {
    await compare(async () => answer);
    expect(status()).toMatch(words);
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([
    ["not_a_saved_revision", "It ran from a strategy file, not a saved revision, so there is nothing to compare it with."],
    ["confirmation_run", "It is a holdout confirmation run. Confirmation runs are never compared."],
  ])("never offers or reads a comparison already known to be refused (%s)", async (reason, words) => {
    const read = vi.fn(async (_jobId: string, _signal?: AbortSignal) => loaded(comparison()));
    render(<RevisionComparison jobId={JOB} read={read} refusal={reason} />);
    await act(async () => {});
    expect(screen.queryByRole("button")).toBeNull();
    expect(status()).toBe(`This result cannot be compared. ${words}`);
    expect(read).not.toHaveBeenCalled();
  });

  it.each([
    ["no network", new TypeError("Failed to fetch")],
    ["a deadline that passed", new Error("read timed out after 30000ms")],
  ])("says the workstation did not answer after %s", async (_case, failure) => {
    await compare(async () => {
      throw failure;
    });
    expect(screen.getByRole("alert").textContent).toBe(
      "The workstation did not answer, so nothing was compared. Check that Krellbot is still running, then try again.",
    );
    expect(screen.getByRole("button", { name: "Compare again" })).toBeTruthy();
  });

  it("asks once while it waits and never shows a stale answer", async () => {
    const answers: Array<(value: RevisionComparisonRead) => void> = [];
    const read = vi.fn(
      (_jobId: string, _signal?: AbortSignal) =>
        new Promise<RevisionComparisonRead>((resolve) => {
          answers.push(resolve);
        }),
    );
    const view = render(<RevisionComparison jobId={JOB} read={read} />);
    const button = screen.getByRole("button", { name: "Compare saved revisions" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(read).toHaveBeenCalledTimes(1);
    expect(button.textContent).toBe("Comparing saved revisions…");
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(status()).toBe(
      "Comparing saved revisions. Each is checked against its saved revision, run record, receipt and costs record.",
    );
    const signal = read.mock.calls[0][1] as AbortSignal;

    // Another job is opened while the first answer is on its way: that answer is dropped.
    view.rerender(<RevisionComparison jobId="job-other" read={read} />);
    expect(signal.aborted).toBe(true);
    await act(async () => answers[0](loaded(comparison())));
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Compare saved revisions" })).toBeTruthy();
    expect(status()).toBe("");

    // An answer naming another job than the one asked for is not shown either.
    fireEvent.click(screen.getByRole("button", { name: "Compare saved revisions" }));
    await act(async () => answers[1](loaded(comparison())));
    expect(screen.queryByRole("table")).toBeNull();
    expect(status()).toMatch(/cannot check/);
  });
});

describe("Reading a comparison", () => {
  function stub(status: number, payload: unknown) {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  const served = { schema_version: "1", basis: "backtest", ...comparison() };

  it("reads the route and checks the body against the job asked for", async () => {
    const fetchMock = stub(200, served);
    const answer = await createHttpClient().getRevisionComparison!(JOB);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/v1/jobs/${JOB}/revision-comparison`);
    expect(answer).toEqual({ status: "loaded", comparison: comparison() });
  });

  it.each([
    [409, { code: "comparison_unavailable", reason: "holdout_overlap" }, { status: "refused", reason: "holdout_overlap" }],
    [429, { code: "comparison_busy" }, { status: "busy" }],
    [404, { code: "not_found" }, { status: "missing" }],
    [200, { ...served, job_id: "job-other" }, { status: "unreadable" }],
  ])("maps a %s answer", async (code, payload, expected) => {
    stub(code, payload);
    expect(await createHttpClient().getRevisionComparison!(JOB)).toEqual(expected);
  });

  it("throws for a server error", async () => {
    stub(500, {});
    await expect(createHttpClient().getRevisionComparison!(JOB)).rejects.toThrow("request failed: 500");
  });

  it("reads nothing it cannot check", () => {
    const columns = comparison().columns;
    const first = columns[0];
    const second = columns[1];
    for (const broken of [
      { ...served, columns: [columns[1], columns[0]] },
      { ...served, columns: [columns[0], columns[0]] },
      { ...served, columns: [{ ...first, total_return_pct: 2.3 }] },
      { ...served, columns: [{ ...first, total_return_pct: "1e4" }] },
      { ...served, columns: [{ ...first, saved_at: "2026-12-01 00:00:00" }] },
      { ...served, columns: [first, { ...second, differences: [{ path: "" }] }] },
      { ...served, columns: [first, { ...second, differences: [{ path: "label", value: "1" }] }] },
      { ...served, columns: [first, { ...second, differences: [{ path: "label", value: 1, this_result: "2" }] }] },
      { ...served, columns: [first, { ...second, differences_unlisted: -1 }] },
      { ...served, columns: [] },
      { ...served, conditions: { ...served.conditions, starting_cash: 10000 } },
      { ...served, left_out: [{ revision_id: revision(1), job_id: "job-1" }] },
      { ...served, basis: "market" },
      { ...served, unlisted: -1 },
    ]) {
      expect(readRevisionComparison(broken, JOB)).toBeNull();
    }
    expect(readRevisionComparison(served, JOB)).toEqual(comparison());
    // A bound past the calendar's range is still a whole number the server accepts.
    const far = { ...served, conditions: { ...served.conditions, to_ms: 9007199254740991 } };
    expect(readRevisionComparison(far, JOB)?.conditions.to_ms).toBe(9007199254740991);
  });
});

describe("In a research result", () => {
  function researchClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
    return {
      submitRun: vi.fn(async () => ({ id: JOB, state: "running" })),
      getJob: vi.fn(async () => ({ id: JOB, state: "succeeded" })),
      cancelJob: vi.fn(),
      getResultDownload: vi.fn(),
      getResult: vi.fn(async () => ({
        legacy_receipt: { equity_curve: [0, 1.5] },
        trace: [0, 3600000, 7200000].map((bar_ts, index) => ({
          bar_ts,
          input: { close: 100 + index },
          target: { reason: "flat" },
          conditions: [],
        })),
      })),
      getTimedEquity: vi.fn(async () => ({ status: "missing" as const })),
      getRevisionComparison: vi.fn(async () => loaded(comparison())),
      ...overrides,
    };
  }

  function runFromTheForm(): void {
    fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "fixtures/synthetic.csv" } });
    fireEvent.change(screen.getByLabelText(/fee basis points/i), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  }

  it("keeps one comparison beside one per-bar equity panel, and its answer, when the result redraws", async () => {
    const client = researchClient();
    const opened = { id: JOB };
    const view = render(<ResearchView client={client} openedJob={opened} />);
    const section = await screen.findByTestId("research-revision-comparison");
    fireEvent.click(within(section).getByRole("button", { name: "Compare saved revisions" }));
    await within(section).findByRole("table");

    view.rerender(<ResearchView client={client} openedJob={opened} />);
    await act(async () => {});
    const result = screen.getByTestId("research-result");
    expect(within(result).getAllByTestId("research-timed-equity")).toHaveLength(1);
    expect(within(result).getAllByTestId("research-revision-comparison")).toHaveLength(1);
    expect(within(result).getByRole("table", { name: "5 revisions shown of 5" })).toBeTruthy();
    expect(client.getRevisionComparison).toHaveBeenCalledTimes(1);
  });

  it("does not offer to compare a run made here from a strategy file, and reads nothing", async () => {
    const client = researchClient();
    render(<ResearchView client={client} />);
    runFromTheForm();
    const section = await screen.findByTestId("research-revision-comparison");
    expect(within(section).queryByRole("button")).toBeNull();
    expect(within(section).getByRole("status").textContent).toBe(
      "This result cannot be compared. It ran from a strategy file, not a saved revision, so there is nothing to " +
        "compare it with.",
    );
    expect(client.getRevisionComparison).not.toHaveBeenCalled();
  });

  it("drops what it knew of the run made here once another result is opened", async () => {
    const client = researchClient();
    const view = render(<ResearchView client={client} />);
    runFromTheForm();
    const refused = await screen.findByTestId("research-revision-comparison");
    expect(within(refused).queryByRole("button")).toBeNull();

    view.rerender(<ResearchView client={client} openedJob={{ id: "job-stored" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Compare saved revisions" }));
    await act(async () => {});
    expect(client.getRevisionComparison).toHaveBeenCalledTimes(1);
    expect(client.getRevisionComparison).toHaveBeenCalledWith("job-stored", expect.anything());
  });

  it("offers to compare a run made here from a saved revision", async () => {
    const client = researchClient();
    render(<ResearchView client={client} revisionId={revision(1)} />);
    runFromTheForm();
    const section = await screen.findByTestId("research-revision-comparison");
    fireEvent.click(within(section).getByRole("button", { name: "Compare saved revisions" }));
    await within(section).findByRole("table");
    expect(client.getRevisionComparison).toHaveBeenCalledWith(JOB, expect.anything());
  });
});
