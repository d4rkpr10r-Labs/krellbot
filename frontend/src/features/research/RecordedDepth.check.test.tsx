/**
 * Recorded depth at a Research bar's open (M-03b): the first fill a backtest
 * recorded on the selected bar, checked on request against the book this
 * workstation recorded at that open, shown as the server answered. In-memory
 * fakes of the loopback API; synthetic amounts, never market data or
 * performance.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FillLeg, RecordedDepth as Depth, RecordedDepthRead } from "./client";
import { RecordedDepth } from "./RecordedDepth";

afterEach(cleanup);

const JOB = "job-depth";
const OPEN = 10800000;
const buy: FillLeg = { side: "buy", price: "100.3000", qty: "99.60129601", fee: "9.990009989803", is_stop: false };
const receipt = { venue: "kraken", pair: "SUIUSD" };
const NOTE =
  "One isolated order against one recorded book, not evidence of a real fill. No order is sent, and the " +
  "backtest, its balances and its later bars stay as they are.";

function compared(overrides: Partial<Depth> = {}): Depth {
  return {
    job_id: JOB,
    bar_ts: OPEN,
    venue: "kraken",
    pair: "SUIUSD",
    fee_bps: 10,
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    order: { side: "buy", quantity: "99.60129601", price: "100.3000" },
    stop_excluded: true,
    status: "compared",
    reason: null,
    book: { sequence: 7, observed_ms: OPEN - 500, age_ms: 500, truncated: false, book_sha256: "c3".repeat(32) },
    fill: {
      status: "partial",
      requested: "99.60129601",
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

function unknown(reason: string, book: Depth["book"] = null): Depth {
  return { ...compared(), status: "unknown", reason, book, fill: null, unused: null };
}

type Read = (jobId: string, barTs: number, signal?: AbortSignal) => Promise<RecordedDepthRead>;

function shown(read: Read, leg: FillLeg = buy, barTs = OPEN) {
  return render(<RecordedDepth jobId={JOB} barTs={barTs} leg={leg} receipt={receipt} read={read} />);
}

async function ask() {
  fireEvent.click(screen.getByRole("button", { name: "Check recorded depth" }));
  await act(async () => {});
  return screen.getByTestId("research-recorded-depth");
}

async function check(read: Read, leg: FillLeg = buy) {
  shown(read, leg);
  return ask();
}

const status = (): string => screen.getByTestId("research-recorded-depth-status").textContent ?? "";

/** The readout's value for a label, as shown. */
function value(term: string): string | null | undefined {
  return within(screen.getByTestId("research-recorded-depth-result")).getByText(term).nextElementSibling?.textContent;
}

describe("Checking a bar's first fill against recorded depth", () => {
  it("reads nothing until asked, then shows what would and would not fill, the fee and the volume left", async () => {
    const read = vi.fn(async (_jobId: string, _barTs: number, _signal?: AbortSignal) => ({
      status: "loaded" as const,
      depth: compared(),
    }));
    shown(read);
    expect(read).not.toHaveBeenCalled();
    expect(screen.getByText(NOTE)).toBeTruthy();
    const section = await ask();

    expect(read).toHaveBeenCalledTimes(1);
    expect(read.mock.calls[0].slice(0, 2)).toEqual([JOB, OPEN]);
    expect(status()).toBe("The recorded book could have filled only part of this order.");
    expect(value("Market")).toBe("Kraken · SUI/USD");
    expect(value("Order checked")).toBe("Buy 99.60129601 SUI, filled in the backtest at 100.3000 USD");
    expect(value("Book used")).toBe("Recorded 1970-01-01 02:59:59.500 UTC, 500 ms before the open");
    expect(value("Would fill")).toBe("2.00000000 SUI");
    expect(value("Would not fill")).toBe(
      "97.60129601 SUI, because the recorded levels ran out, and deeper liquidity is unknown",
    );
    expect(value("Cost at book prices")).toBe("200.5 USD");
    expect(value("Fee")).toBe("0.2005 USD, at the run's 10 bps");
    expect(value("Unused volume")).toBe("0 SUI left on the asks");
    expect(within(section).getByText(/The stop later on this bar is not checked\./)).toBeTruthy();
    expect(within(section).getByText("Only recorded levels count: liquidity past the last recorded level is unknown.")).toBeTruthy();
    expect(within(section).getByText(NOTE)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("names a sell's proceeds and the bids it left, and a book the recorder cut to 50 levels", async () => {
    const sell: FillLeg = { side: "sell", price: "95.7120", qty: "99.60129601", fee: "9.53303924370912", is_stop: false };
    await check(async () => ({
      status: "loaded",
      depth: compared({
        order: { side: "sell", quantity: "99.60129601", price: "95.7120" },
        stop_excluded: false,
        book: { sequence: 3, observed_ms: OPEN - 15000, age_ms: 15000, truncated: true, book_sha256: "c3".repeat(32) },
        fill: {
          status: "filled",
          requested: "99.60129601",
          filled: "99.60129601",
          remaining: "0.00000000",
          unfilled_because: null,
          fee: "9.521883898556",
          notional: "9521.883898556",
          legs: [{ price: "95.6", quantity: "99.60129601", fee: "9.521883898556" }],
        },
        unused: "160.89870399",
      }),
    }), sell);

    expect(status()).toBe("The recorded book could have filled all of this order.");
    expect(value("Would not fill")).toBe("Nothing");
    expect(value("Proceeds at book prices")).toBe("9521.883898556 USD");
    expect(value("Unused volume")).toBe("160.89870399 SUI left on the bids");
    expect(value("Book used")).toBe("Recorded 1970-01-01 02:59:45.000 UTC, 15000 ms before the open");
    expect(
      screen.getByText(
        "The recorder kept only the best 50 levels of this book. Only recorded levels count: liquidity past the " +
          "last recorded level is unknown.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/The stop later on this bar/)).toBeNull();
  });

  it.each([
    ["gap", unknown("gap"), "The recording has a gap, a failed read or a clock change around the open, so the book in force then is not known."],
    ["not_recorded", unknown("not_recorded"), "No book was recorded for this market at or before the bar opened."],
    [
      "stale",
      unknown("stale", { sequence: 4, observed_ms: OPEN - 15001, age_ms: 15001, truncated: null, book_sha256: null }),
      "The newest book before the open was recorded more than 15 seconds earlier. That book was 15001 ms old.",
    ],
    ["invalid_book", unknown("invalid_book"), "The book recorded at the open fails its checks, so it is not used."],
    ["read_failed", unknown("read_failed"), "The recording couldn't be read just now. Try again."],
    ["order_out_of_range", unknown("order_out_of_range"), "This order's size is outside what a recorded book can be checked against."],
    ["fee_out_of_range", unknown("fee_out_of_range"), "This run's fee rate is outside the 0 to 10000 bps a fill can be checked at."],
  ])("says the outcome is unknown and why (%s), with no figure", async (_reason, depth, words) => {
    await check(async () => ({ status: "loaded", depth }));
    expect(status()).toBe(`Unknown. ${words}`);
    expect(value("Market")).toBe("Kraken · SUI/USD");
    expect(screen.queryByText("Would fill")).toBeNull();
    expect(screen.queryByText("Book used")).toBeNull();
    expect(screen.getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it.each([
    ["holdout", "Bars of a confirmation run, and bars inside a run's declared holdout, are never checked.", false],
    ["fills_unverified", "This run's fills record is missing, damaged or incomplete, so there is no fill to check.", false],
    ["repeated_time", "Another row in this trace has the same time, so the run's fills cannot say which row they belong to.", false],
    ["unreadable", "This run's records couldn't be read just now. Try again.", true],
    ["not_finished", "The run has not finished. Check again when it has.", true],
  ])("says plainly why a fill cannot be checked (%s), and offers again only what can change", async (reason, words, again) => {
    await check(async () => ({ status: "refused", reason }));
    expect(status()).toBe(`This bar's fill can't be checked. ${words}`);
    expect(screen.queryByRole("button", { name: "Check again" }) !== null).toBe(again);
  });

  it("moves focus to the panel's title when a refusal that cannot change takes away the button it was on", async () => {
    shown(async () => ({ status: "refused", reason: "market_unsupported" }));
    const button = screen.getByRole("button", { name: "Check recorded depth" });
    button.focus();
    fireEvent.click(button);
    await act(async () => {});
    expect(screen.queryByRole("button")).toBeNull();
    expect(document.activeElement).toBe(screen.getByText("Recorded depth at this bar's open"));
  });

  it("keeps focus on another control the user moved to while it checked", async () => {
    const read: Read = async () => ({ status: "refused", reason: "market_unsupported" });
    render(
      <>
        <RecordedDepth jobId={JOB} barTs={OPEN} leg={buy} receipt={receipt} read={read} />
        <button type="button">Elsewhere</button>
      </>,
    );
    const button = screen.getByRole("button", { name: "Check recorded depth" });
    button.focus();
    fireEvent.click(button);
    const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
    elsewhere.focus();
    await act(async () => {});
    expect(screen.queryByRole("button", { name: /Check/ })).toBeNull();
    expect(document.activeElement).toBe(elsewhere);
  });

  it.each([
    ["no network", new TypeError("Failed to fetch")],
    ["a deadline that passed", new Error("read timed out after 10000ms")],
  ])("says the workstation did not answer after %s", async (_case, failure) => {
    await check(async () => {
      throw failure;
    });
    expect(screen.getByRole("alert").textContent).toBe(
      "The workstation did not answer, so nothing was checked. Check that Krellbot is still running, then try again.",
    );
    expect(screen.getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("never shows a check of another fill than the one on screen", async () => {
    await check(async () => ({
      status: "loaded",
      depth: compared({ order: { side: "buy", quantity: "99.6012960", price: "100.3000" } }),
    }));
    expect(screen.queryByTestId("research-recorded-depth-result")).toBeNull();
    expect(status()).toBe("The check came back in a form this screen cannot verify, so nothing is shown. Try again.");
  });

  it("says at once that a stop's fill cannot be matched to a book, and reads nothing", async () => {
    const read = vi.fn(async () => ({ status: "loaded" as const, depth: compared() }));
    shown(read, { side: "sell", price: "89.73000", qty: "99.60129601", fee: "8.9372242909773", is_stop: true });
    await act(async () => {});
    expect(screen.queryByRole("button")).toBeNull();
    expect(status()).toBe(
      "Unknown. This bar's first fill is a stop. The candle does not say when inside the bar the stop fired, so " +
        "no book can be matched to it.",
    );
    expect(read).not.toHaveBeenCalled();
  });

  it.each([
    ["another bar", { jobId: JOB, barTs: OPEN + 3600000 }],
    ["another job, and so another run's market", { jobId: "job-other", barTs: OPEN }],
  ])("asks once while it waits, keeps focus on its button, and drops an answer once %s is shown", async (_case, next) => {
    const answers: Array<(value: RecordedDepthRead) => void> = [];
    const read = vi.fn(
      (_jobId: string, _barTs: number, _signal?: AbortSignal) =>
        new Promise<RecordedDepthRead>((resolve) => {
          answers.push(resolve);
        }),
    );
    const view = shown(read);
    const button = screen.getByRole("button", { name: "Check recorded depth" });
    button.focus();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(read).toHaveBeenCalledTimes(1);
    expect(button.textContent).toBe("Checking recorded depth…");
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    // Not disabled: a keyboard user's focus stays on it while it waits.
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(document.activeElement).toBe(button);
    expect(status()).toBe("Checking the book recorded at this bar's open.");
    const signal = read.mock.calls[0][2] as AbortSignal;

    // Another bar or job is shown while the first answer is on its way: that answer is dropped.
    view.rerender(<RecordedDepth jobId={next.jobId} barTs={next.barTs} leg={buy} receipt={receipt} read={read} />);
    expect(signal.aborted).toBe(true);
    await act(async () => answers[0]({ status: "loaded", depth: compared() }));
    expect(screen.queryByTestId("research-recorded-depth-result")).toBeNull();
    expect(screen.getByRole("button", { name: "Check recorded depth" })).toBeTruthy();
    expect(status()).toBe("");
  });

  it("shows the new bar's answer even when the old bar's answer arrives after the new check began", async () => {
    const answers: Array<(value: RecordedDepthRead) => void> = [];
    const read = vi.fn(
      (_jobId: string, _barTs: number, _signal?: AbortSignal) =>
        new Promise<RecordedDepthRead>((resolve) => {
          answers.push(resolve);
        }),
    );
    const later = OPEN + 3600000;
    const view = shown(read);
    fireEvent.click(screen.getByRole("button", { name: "Check recorded depth" }));
    view.rerender(<RecordedDepth jobId={JOB} barTs={later} leg={buy} receipt={receipt} read={read} />);
    fireEvent.click(screen.getByRole("button", { name: "Check recorded depth" }));
    await act(async () => answers[0]({ status: "loaded", depth: compared() }));
    expect(status()).toBe("Checking the book recorded at this bar's open.");
    await act(async () => answers[1]({ status: "loaded", depth: unknown("not_recorded") }));
    expect(status()).toBe("Unknown. No book was recorded for this market at or before the bar opened.");
  });

  it("drops the read in flight when it leaves the screen", async () => {
    const read = vi.fn((_jobId: string, _barTs: number, _signal?: AbortSignal) => new Promise<RecordedDepthRead>(() => {}));
    const view = shown(read);
    fireEvent.click(screen.getByRole("button", { name: "Check recorded depth" }));
    const signal = read.mock.calls[0][2] as AbortSignal;
    view.unmount();
    expect(signal.aborted).toBe(true);
  });
});
