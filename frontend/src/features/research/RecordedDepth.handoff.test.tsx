/**
 * A checked Research fill carried into the depth, delay and queue study (M-04b, ADR 0717): the study opens
 * under a compared check with that exact fill, book and fee, keeps everything typed in it while the panel
 * checks again, measures a delay from the bar's open, and shows only an answer for the fill it carries.
 * In-memory fakes of the loopback API; synthetic amounts, never market data or performance.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import type { FillLeg, RecordedDepth as Depth, RecordedDepthRead } from "./client";
import { RecordedDepth } from "./RecordedDepth";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const JOB = "job-depth";
const OPEN = 10800000;
const QTY = "99.60129601";
const RUN = "a1".repeat(32);
const RECEIPT = "b2".repeat(32);
const BOOK = "c3".repeat(32);
const LATER = "d4".repeat(32);
const buy: FillLeg = { side: "buy", price: "100.3000", qty: QTY, fee: "9.990009989803", is_stop: false };
const OPENER = "Vary depth, delay and queue for this fill";
const unavailable = "Estimate unavailable. Refresh the recording and try again.";

function compared(overrides: Partial<Depth> = {}): Depth {
  return {
    job_id: JOB,
    bar_ts: OPEN,
    venue: "kraken",
    pair: "SUIUSD",
    fee_bps: 10,
    run_id: RUN,
    receipt_canonical_sha256: RECEIPT,
    order: { side: "buy", quantity: QTY, price: "100.3000" },
    stop_excluded: true,
    status: "compared",
    reason: null,
    book: { sequence: 7, observed_ms: OPEN - 500, age_ms: 500, truncated: false, book_sha256: BOOK },
    fill: {
      status: "partial",
      requested: QTY,
      filled: "2.00000000",
      remaining: "97.60129601",
      unfilled_because: "end_of_recorded_depth",
      fee: "0.2005",
      notional: "200.5",
      legs: [
        { price: "100", quantity: "1.5", fee: "0.15" },
        { price: "101", quantity: "0.5", fee: "0.0505" },
      ],
    },
    unused: "0",
    ...overrides,
  };
}

const source = { job_id: JOB, bar_ts: OPEN, run_id: RUN, receipt_canonical_sha256: RECEIPT };
const unknownCheck: Depth = { ...compared(), status: "unknown", reason: "stale", fill: null, unused: null };

/** The study's receipt for the carried buy: two levels at the run's 10 bps, exactly. */
function receipt(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: "1",
    venue: "kraken",
    pair: "SUIUSD",
    sequence: 7,
    observed_ms: OPEN - 500,
    gap: null,
    side: "buy",
    limit: null,
    status: "partial",
    requested: QTY,
    filled: "2.00000000",
    remaining: "97.60129601",
    unfilled_because: "end_of_recorded_depth",
    fee: "0.2005",
    fee_bps: 10,
    notional: "200.5",
    cash_delta: "-200.7005",
    quantity_delta: "2.00000000",
    legs: [
      { price: "100", quantity: "1.5", fee: "0.15" },
      { price: "101", quantity: "0.5", fee: "0.0505" },
    ],
    fill_model: { id: "depth_constrained", version: 1, size: "observed_depth_only" },
    book_sha256: BOOK,
    ordered_fill_sha256: "e".repeat(64),
    ledger_delta_sha256: "f".repeat(64),
    research: source,
    receipt_sha256: "9".repeat(64),
    ...overrides,
  };
}

const best = { status: "partial", filled: "1.5", remaining: "98.10129601", fee: "0.15", cash_delta: "-150.15" };
const whole = { status: "partial", filled: "2.00000000", remaining: "97.60129601", fee: "0.2005", cash_delta: "-200.7005" };

/** The four rows of a 15 s study: the book at the open, then the first book 29.5 s after the open. */
function study() {
  const row = (levels: number, delay: number, sequence: number, effective: number, book: string, amounts: object) => ({
    levels,
    delay_ms: delay,
    sequence,
    effective_delay_ms: effective,
    book_sha256: book,
    ordered_fill_sha256: levels === 1 ? "1".repeat(64) : "e".repeat(64),
    ledger_delta_sha256: levels === 1 ? "2".repeat(64) : "f".repeat(64),
    ...amounts,
  });
  return {
    model: "recorded_latency_v1",
    delay_ms: 15000,
    baseline_sha256: "9".repeat(64),
    study_sha256: "8".repeat(64),
    variants: [
      row(1, 0, 7, 0, BOOK, best),
      row(50, 0, 7, 0, BOOK, whole),
      row(1, 15000, 9, 29500, LATER, best),
      row(50, 15000, 9, 29500, LATER, whole),
    ],
  };
}

type Read = (jobId: string, barTs: number, signal?: AbortSignal) => Promise<RecordedDepthRead>;

function shown(read: Read, leg: FillLeg = buy) {
  return render(
    <RecordedDepth jobId={JOB} barTs={OPEN} leg={leg} receipt={{ venue: "kraken", pair: "SUIUSD" }} read={read} />,
  );
}

const loaded = (depth: Depth): Read => async () => ({ status: "loaded", depth });

async function checked(read: Read, leg: FillLeg = buy) {
  shown(read, leg);
  fireEvent.click(screen.getByTestId("research-recorded-depth-check"));
  await act(async () => {});
}

/** Opens the study under the check, and returns it. */
async function opened(): Promise<HTMLElement> {
  fireEvent.click(screen.getByText(OPENER));
  await screen.findByRole("group", { name: "Depth, delay and queue" });
  return screen.getByText(OPENER).closest("details") as HTMLElement;
}

function replying(...replies: Response[]) {
  const fetch = vi.fn();
  for (const reply of replies) fetch.mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function simulate(study: HTMLElement) {
  fireEvent.click(within(study).getByRole("button", { name: "Simulate fill" }));
  await act(async () => {});
}

describe("Carrying a checked fill into the depth, delay and queue study", () => {
  it("opens under a compared check with that exact fill, book and fee, and sends nothing to retype", async () => {
    const fetch = replying(Response.json(receipt()));
    shown(loaded(compared()));
    expect(screen.queryByText(OPENER)).toBeNull();
    fireEvent.click(screen.getByTestId("research-recorded-depth-check"));
    await act(async () => {});
    const study = await opened();

    expect(study.textContent).toContain(
      `Buy ${QTY}, the backtest's first fill on this bar at 100.3000, in job ${JOB}. Book #7, recorded 500 ms ` +
        "before the bar opened. Fee: the run's 10 bps.",
    );
    expect(study.textContent).toContain("A delay counts from the bar's open.");
    // One order, or identical copies sharing depth: never called an isolated order when it is not.
    expect(study.textContent).toContain(
      "Each estimate walks recorded books for this order alone or, with depth shared in arrival order, for " +
        "identical copies of it after a hypothetical order ahead. It is not a fill.",
    );
    expect(study.textContent).not.toMatch(/isolated/);
    // Nothing of the order is typed: no snapshot, side, quantity or limit fields, and no list of snapshots.
    for (const label of ["Book sequence", "Side", "Base quantity", "Limit price (optional)"]) {
      expect(within(study).queryByLabelText(label)).toBeNull();
    }
    expect(within(study).queryByRole("button", { name: "Show earlier snapshots" })).toBeNull();
    await simulate(study);

    expect(fetch).toHaveBeenCalledTimes(1);
    const [url, request] = fetch.mock.calls[0];
    expect(url).toBe("/api/v1/paper/depth-fill");
    expect(JSON.parse(request.body)).toEqual({
      venue: "kraken",
      pair: "SUIUSD",
      sequence: 7,
      side: "buy",
      quantity: QTY,
      limit: null,
      research: { ...source, book_sha256: BOOK },
    });
    const status = within(study).getByRole("status");
    expect(status.textContent).toMatch(new RegExp(`^2\\.00000000 of ${QTY} would fill \\(estimate\\)`));
    expect(status.textContent).toMatch(/Estimated fee 0\.2005 at 10 bps/);
  });

  it("varies delay and queue on the carried book, and times a delayed book from the bar's open", async () => {
    const errors = vi.spyOn(console, "error");
    const fetch = replying(Response.json(receipt({ sensitivity: study() })));
    await checked(loaded(compared()));
    const view = await opened();
    fireEvent.click(within(view).getByLabelText("Compare depth and delay"));
    await simulate(view);

    expect(JSON.parse(fetch.mock.calls[0][1].body).sensitivity).toEqual({ model: "recorded_latency_v1", delay_ms: 15000 });
    const table = await within(view).findByRole("table", { name: "Depth and delay variants" });
    const rows = within(table).getAllByRole("row").slice(1);
    const cells = (row: HTMLElement) => [...row.children].map((cell) => cell.textContent);
    const atOpen = `#7 · ${plainTime(OPEN - 500, { seconds: true }).text}`;
    const delayed = `#9 · ${plainTime(OPEN + 29500, { seconds: true }).text}`;
    expect(rows.map(cells).map((row) => row.slice(0, 4))).toEqual([
      ["Best level only", "None", atOpen, "0 ms"],
      ["Up to 50 levels", "None", atOpen, "0 ms"],
      ["Best level only", "15,000 ms", delayed, "29,500 ms"],
      ["Up to 50 levels", "15,000 ms", delayed, "29,500 ms"],
    ]);
    // To the millisecond: the delayed book was recorded 29.5 s after the open, not after the checked book.
    const times = [...table.querySelectorAll("time")].map((time) => time.getAttribute("dateTime"));
    expect(times).toEqual([OPEN - 500, OPEN - 500, OPEN + 29500, OPEN + 29500].map((ms) => new Date(ms).toISOString()));
    expect(errors.mock.calls.flat().join(" ")).not.toMatch(/same key/);
  });

  it("keeps the study and everything typed in it while the panel checks again", async () => {
    let answer: (read: RecordedDepthRead) => void = () => {};
    const reads = vi
      .fn<Read>()
      .mockResolvedValueOnce({ status: "loaded", depth: compared() })
      .mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)))
      .mockResolvedValueOnce({ status: "loaded", depth: compared({ book: { ...compared().book!, sequence: 8, book_sha256: LATER } }) });
    await checked(reads);
    const view = await opened();
    // Mounted empty with the study, so a notice is announced once, politely, when it appears.
    const notices = view.querySelectorAll('[aria-live="polite"]');
    expect([notices.length, notices[0].textContent, notices[0].getAttribute("role")]).toEqual([1, "", null]);
    fireEvent.click(within(view).getByLabelText("Compare depth and delay"));
    fireEvent.change(within(view).getByLabelText("Delay in milliseconds"), { target: { value: "2000" } });

    // A check in flight, then the same fill and book again: the study, and the half-typed delay, stay.
    fireEvent.click(screen.getByTestId("research-recorded-depth-check"));
    await act(async () => {});
    expect(screen.getByText(OPENER).closest("details")).toBe(view);
    // Nothing is said while the check runs: the study still matches the last check that finished.
    expect(notices[0].textContent).toBe("");
    await act(async () => {
      answer({ status: "loaded", depth: compared() });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(screen.getByText(OPENER).closest("details")).toBe(view);
    expect((within(view).getByLabelText("Delay in milliseconds") as HTMLInputElement).value).toBe("2000");
    expect(notices[0].textContent).toBe("");

    // A check that names another book: the study says so and keeps what it carries and what was typed.
    fireEvent.click(screen.getByTestId("research-recorded-depth-check"));
    await act(async () => {});
    expect(notices[0].textContent).toBe(
      "The check above now names another fill or book. This study keeps the ones it opened with: close it and " +
        "open it again to carry the new check.",
    );
    expect(view.querySelectorAll('[aria-live="polite"]')).toHaveLength(1);
    expect(within(view).getAllByRole("status")).toHaveLength(1);
    expect(view.textContent).toContain("Book #7, recorded 500 ms before the bar opened.");
    expect((within(view).getByLabelText("Delay in milliseconds") as HTMLInputElement).value).toBe("2000");
    const fetch = replying(Response.json(receipt()));
    await simulate(view);
    const sent = JSON.parse(fetch.mock.calls[0][1].body);
    expect([sent.sequence, sent.research.book_sha256]).toEqual([7, BOOK]);

    // Closing and opening it again is the person's choice, and carries the newer check.
    fireEvent.click(screen.getByText(OPENER));
    await waitFor(() => expect(within(view).queryByRole("group")).toBeNull());
    await opened();
    expect(screen.getByText(OPENER).closest("details")!.textContent).toContain("Book #8, recorded 500 ms");
  });

  it.each<[string, (reads: ReturnType<typeof vi.fn<Read>>) => unknown]>([
    ["is refused", (reads) => reads.mockResolvedValueOnce({ status: "refused", reason: "unreadable" })],
    ["comes back unknown", (reads) => reads.mockResolvedValueOnce({ status: "loaded", depth: unknownCheck })],
    ["comes back in a form it cannot verify", (reads) => reads.mockResolvedValueOnce({ status: "unreadable" })],
    ["finds the job gone", (reads) => reads.mockResolvedValueOnce({ status: "missing" })],
    ["fails", (reads) => reads.mockRejectedValueOnce(new Error("The check could not finish."))],
  ])("keeps an open study when the panel's next check %s, and says only that it did not compare the fill", async (_, next) => {
    const reads = vi.fn<Read>().mockResolvedValueOnce({ status: "loaded", depth: compared() });
    next(reads);
    await checked(reads);
    const view = await opened();
    fireEvent.click(screen.getByTestId("research-recorded-depth-check"));
    await act(async () => {});

    expect(screen.getByText(OPENER).closest("details")).toBe(view);
    expect(view.querySelector('[aria-live="polite"]')!.textContent).toBe(
      "The latest check did not compare this fill, for the reason shown above. This study keeps the fill and book " +
        "it opened with, and an estimate is refused if they no longer match the run's records and the recording.",
    );
    // Closed, there is nothing left to carry, so the study goes.
    fireEvent.click(screen.getByText(OPENER));
    await waitFor(() => expect(screen.queryByText(OPENER)).toBeNull());
  });

  it.each<[string, Record<string, unknown>]>([
    ["no Research source", { research: undefined }],
    ["another job", { research: { ...source, job_id: "job-other" } }],
    ["another run", { research: { ...source, run_id: "0".repeat(64) } }],
    ["a source with more in it", { research: { ...source, price: "100.3000" } }],
    ["another book", { book_sha256: LATER }],
    ["a 65-character book digest", { book_sha256: BOOK + "0" }],
    ["the paper venue's fee instead of the run's", { fee_bps: 40, fee: "0.802", legs: undefined }],
    ["another quantity", { requested: "99.6012960100" }],
  ])("refuses an answer with %s", async (_, change) => {
    const body = receipt(change);
    if ("legs" in change) {
      // At 40 bps every level's fee is four times as much, so only the fee rate differs.
      Object.assign(body, {
        legs: [
          { price: "100", quantity: "1.5", fee: "0.6" },
          { price: "101", quantity: "0.5", fee: "0.202" },
        ],
        cash_delta: "-201.302",
      });
    }
    replying(Response.json(body));
    await checked(loaded(compared()));
    const view = await opened();
    await simulate(view);

    expect(within(view).getByRole("alert").textContent).toBe(unavailable);
    expect(within(view).getByRole("status").textContent).toBe("");
  });

  it.each([
    [
      409,
      false,
      "The run's records or the recording no longer match the fill and book this study carries, or couldn't be " +
        "read just now, so nothing was estimated. Check again above. If the check changed, reopen this study.",
    ],
    [400, true, "Check the size ahead. Use a plain decimal, and 1 to 16 orders."],
    [403, false, "This page's session has ended. Reload the page, then try again."],
  ])("says plainly what a %i means for a carried fill", async (status, shared, words) => {
    replying(Response.json({ code: "x" }, { status }));
    await checked(loaded(compared()));
    const view = await opened();
    if (shared) fireEvent.click(within(view).getByLabelText("Share depth in arrival order"));
    await simulate(view);

    expect(within(view).getByRole("alert").textContent).toBe(words);
  });

  it("says a delayed book was not recorded that long after the bar opened, where a carried delay counts from", async () => {
    const unknownRow = (levels: number) => ({ levels, delay_ms: 15000, status: "unavailable", reason: "not_recorded" });
    const late = study();
    replying(Response.json(receipt({ sensitivity: { ...late, variants: [...late.variants.slice(0, 2), unknownRow(1), unknownRow(50)] } })));
    await checked(loaded(compared()));
    const view = await opened();
    fireEvent.click(within(view).getByLabelText("Compare depth and delay"));
    await simulate(view);

    const table = await within(view).findByRole("table", { name: "Depth and delay variants" });
    const [, , , lateTop, lateFull] = within(table).getAllByRole("row");
    for (const row of [lateTop, lateFull]) {
      expect(row.lastElementChild!.textContent).toBe("Unknown. No book was recorded this long after the bar opened.");
    }
  });

  it("carries a checked sell as a sell, on the bids it was checked against", async () => {
    const sell: FillLeg = { side: "sell", price: "99.0000", qty: QTY, fee: "9.860528305", is_stop: false };
    const fetch = replying(
      Response.json(
        receipt({
          side: "sell",
          filled: "8",
          remaining: "91.60129601",
          fee: "0.792",
          notional: "792",
          cash_delta: "791.208",
          quantity_delta: "-8",
          legs: [{ price: "99", quantity: "8", fee: "0.792" }],
        }),
      ),
    );
    await checked(loaded(compared({ order: { side: "sell", quantity: QTY, price: "99.0000" } })), sell);
    const view = await opened();

    expect(view.textContent).toContain(`Sell ${QTY}, the backtest's first fill on this bar at 99.0000, in job ${JOB}.`);
    await simulate(view);

    expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({ side: "sell", quantity: QTY, limit: null });
    const status = within(view).getByRole("status");
    expect(status.textContent).toMatch(new RegExp(`^8 of ${QTY} would fill \\(estimate\\)`));
    expect(status.textContent).toMatch(/Estimated fee 0\.792 at 10 bps · Estimated quote change 791\.208/);
  });

  it("does not carry a quantity it would have to round, a check whose outcome is unknown, or a stop", async () => {
    // The panel shows a check only of the very fill above it, so that fill has the long quantity too.
    const long = "1.1234567890123456789";
    await checked(loaded(compared({ order: { side: "buy", quantity: long, price: "100.3000" } })), { ...buy, qty: long });
    fireEvent.click(screen.getByText(OPENER));
    await screen.findByText(
      "This fill's quantity has more digits than a depth study takes, so it is not carried: nothing is rounded.",
    );
    const view = screen.getByText(OPENER).closest("details") as HTMLElement;
    expect(within(view).queryByRole("button", { name: "Simulate fill" })).toBeNull();
    cleanup();

    await checked(loaded(unknownCheck));
    expect(screen.queryByText(OPENER)).toBeNull();
    cleanup();

    shown(loaded(compared()), { ...buy, is_stop: true });
    expect(screen.queryByText(OPENER)).toBeNull();
  });
});
