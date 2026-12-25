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
      run_id: "a1".repeat(32),
      receipt_canonical_sha256: "b2".repeat(32),
      final_equity: `1023${index}.123456789012345678901234567`,
      total_return_pct: `2.3${index}456789012345678`,
      max_drawdown_pct: "0.0000001",
      exposure_pct: "-0.0",
      trade_count: index,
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
    const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual([
      "Figure",
      `This result${revision(1).slice(0, 12)}`,
      ...[2, 3, 4, 5].map((n) => `Revision${revision(n).slice(0, 12)}`),
    ]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      "Final equity",
      "Total return (%)",
      "Max drawdown (%)",
      "Time in market (%)",
      "Trades",
    ]);
    // Exact text as served: no rounding, no exponent, the sign kept.
    expect(within(rows[0]).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(
      [0, 1, 2, 3, 4].map((n) => `1023${n}.123456789012345678901234567`),
    );
    expect(within(rows[1]).getAllByRole("cell")[2].textContent).toBe("2.32456789012345678");
    expect(within(rows[2]).getAllByRole("cell")[0].textContent).toBe("0.0000001");
    expect(within(rows[3]).getAllByRole("cell")[0].textContent).toBe("-0.0");
    expect(within(rows[4]).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["0", "1", "2", "3", "4"]);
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
    expect(screen.getByText(/Nothing is ranked/).textContent).toMatch(/^Backtest figures: simulated fills on historical bars, not market performance\./);
    expect(screen.getByRole("button", { name: "Compare again" })).toBeTruthy();
  });

  it("hides and shows columns, and always shows this result", async () => {
    const section = await compare(async () => loaded(comparison()));
    const choices = within(section).getAllByRole("checkbox");
    expect(choices.map((box) => (box.closest("label") as HTMLElement).textContent)).toEqual(
      [2, 3, 4, 5].map((n) => `Revision ${revision(n).slice(0, 12)}`),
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
      { revision_id: revision(7), job_id: "job-7", reason: "not_finished" },
      { revision_id: "not-hex", job_id: "job-6", reason: "something_new" },
    ];
    value.unlisted = 3;
    await compare(async () => loaded(value));
    const items = within(screen.getByTestId("research-revision-comparison-left-out")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      `Revision ${revision(9).slice(0, 12)} It started with other cash.`,
      `Revision ${revision(8).slice(0, 12)} A locked holdout covers bars it scored, so its figures stay hidden.`,
      `Revision ${revision(7).slice(0, 12)} It is still running. Compare again when it finishes.`,
      "Revision not-hex Left out (something_new).",
    ]);
    expect(screen.getByText("3 more saved revisions left out, not listed.")).toBeTruthy();
    expect(status()).toBe("2 saved revisions side by side, 7 left out.");
  });

  it("says so when no other saved revision ran on these conditions", async () => {
    const value = comparison(1);
    value.left_out = [{ revision_id: revision(5), job_id: "job-5", reason: "other_dataset" }];
    await compare(async () => loaded(value));
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(status()).toMatch(/^No other saved revision of this strategy has a run on exactly these conditions yet/);
    expect(screen.getByText(/It ran on other data\./)).toBeTruthy();
  });

  it.each([
    [{ status: "refused", reason: "equity_unavailable" }, /^This result cannot be compared\. It kept no per-bar equity/],
    [{ status: "busy" }, /^Another comparison is still being worked out\. Try again when it finishes\.$/],
    [{ status: "missing" }, /^Krellbot no longer has this job/],
    [{ status: "unreadable" }, /^The comparison came back in a form this screen cannot check/],
  ] as Array<[RevisionComparisonRead, RegExp]>)("answers %o in plain words and offers to try again", async (answer, words) => {
    await compare(async () => answer);
    expect(status()).toMatch(words);
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Compare again" })).toBeTruthy();
  });

  it.each([
    ["no network", new TypeError("Failed to fetch")],
    ["a deadline that passed", new Error("read timed out after 120000ms")],
  ])("says the workstation did not answer after %s", async (_case, failure) => {
    await compare(async () => {
      throw failure;
    });
    expect(screen.getByRole("alert").textContent).toBe(
      "The workstation did not answer, so nothing was compared. Check that Krellbot is still running, then try again.",
    );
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
    expect(status()).toMatch(/waits for any per-bar read to finish first/);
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
    for (const broken of [
      { ...served, columns: [columns[1], columns[0]] },
      { ...served, columns: [columns[0], columns[0]] },
      { ...served, columns: [{ ...columns[0], total_return_pct: 2.3 }] },
      { ...served, columns: [{ ...columns[0], final_equity: "1e4" }] },
      { ...served, columns: [] },
      { ...served, conditions: { ...served.conditions, starting_cash: 10000 } },
      { ...served, left_out: [{ revision_id: revision(1), job_id: "job-1" }] },
      { ...served, basis: "market" },
      { ...served, unlisted: -1 },
    ]) {
      expect(readRevisionComparison(broken, JOB)).toBeNull();
    }
    expect(readRevisionComparison(served, JOB)).toEqual(comparison());
  });
});

describe("In a research result", () => {
  it("keeps one comparison beside one per-bar equity panel, and its answer, when the result redraws", async () => {
    const client: ResearchClient = {
      submitRun: vi.fn(),
      getJob: vi.fn(),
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
    };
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
});
