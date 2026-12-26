import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchView } from "./ResearchView";
import type { FillLeg, ResearchClient, ResearchFills, StoredResult } from "./client";

afterEach(cleanup);

// Synthetic local data, never market data. The rows and legs are what the
// engine recorded for the sma2 crossover in tests/test_backtest_trade_excursions.py
// (10 bps fee, 20 bps slippage), run through ResearchService: an entry on
// bar 2 with stop 99, an exit on bar 4, an entry on bar 12 stopped on its
// own entry bar, and an entry on the last bar.
const H = 3_600_000;
type Reason = "warmup" | "flat" | "entry" | "exit";

function row(hour: number, close: number, reason: Reason, stop: number | null = null) {
  return {
    bar_ts: hour * H,
    input: { ts_ms: hour * H, open: close, high: close, low: close, close, volume: 100 },
    conditions: [],
    target: { long: reason === "entry", stop_price: stop, reason },
  };
}

const TRACE = [
  row(0, 100, "warmup"),
  row(1, 100, "flat"),
  row(2, 110, "entry", 99),
  row(3, 115, "flat"),
  row(4, 108, "exit"),
  row(5, 100, "flat"),
  row(11, 115, "flat"),
  row(12, 125, "entry", 112.5),
  row(13, 111, "exit"),
  row(14, 111, "flat"),
  row(15, 120, "entry", 108),
];

const leg = (side: "buy" | "sell", price: string, qty: string, fee: string, isStop = false): FillLeg => ({
  side, price, qty, fee, is_stop: isStop,
});

const BUY = leg("buy", "110.2200", "100.00000000", "11.022000000000");
const ENGINE_FILLS: ResearchFills = {
  fills: {
    [3 * H]: [BUY],
    [5 * H]: [leg("sell", "111.7760", "100.00000000", "11.177600000000")],
    [13 * H]: [
      leg("buy", "125.2500", "79.67810196", "9.979682270490"),
      leg("sell", "112.27500", "79.67810196", "8.9458588975590", true),
    ],
  },
};
// The same run with bar 5's low at 95: the stop 99 sells before the exit
// scheduled on bar 4, at min(99, 112) less slippage.
const STOP_BEFORE_EXIT: ResearchFills = {
  fills: { ...ENGINE_FILLS.fills, [5 * H]: [leg("sell", "98.80200", "100.00000000", "9.8802000000000", true)] },
};
// The same run from 0.0000001 cash: every buy rounds to zero and the
// engine records no leg at all.
const TINY_BALANCE: ResearchFills = { fills: {} };

const ENTER = "The entry rule fired while flat, so a buy is scheduled for the next bar's open.";
const EXIT = "The exit rule fired while long, so a sell is scheduled for the next bar's open.";

function client(
  getFills: ResearchClient["getFills"],
  trace: StoredResult["trace"] = TRACE,
): ResearchClient {
  return {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: vi.fn().mockResolvedValue({ legacy_receipt: { pair: "SUIUSD", venue: "kraken" }, trace }),
    getFills,
  };
}

async function select(label: string | number): Promise<HTMLElement> {
  const scroll = await screen.findByTestId("research-trace-scroll");
  fireEvent.click(within(scroll).getByRole("button", { name: String(label) }));
  const detail = await screen.findByTestId("research-bar-detail");
  await within(detail).findByText(/^Decision: (enter|exit|hold|stay flat|unavailable)$/);
  return detail;
}

async function open(fills: ResearchClient["getFills"], label: number, trace?: StoredResult["trace"]) {
  render(<ResearchView client={client(fills, trace)} openedJob={{ id: "job-next-bar" }} />);
  return select(label);
}

const read = (body: ResearchFills | null) => vi.fn().mockResolvedValue(body);
const text = (detail: HTMLElement, id: string) => (within(detail).getByTestId(id).textContent ?? "").trim();
const nextBar = (detail: HTMLElement) => within(detail).getByTestId("research-bar-next-fills");

describe("a signal's decision stays apart from what the run recorded on the next bar", () => {
  it.each([2 * H, 12 * H])(
    "keeps the entry decision on bar %i and says no fill is recorded on the next bar when a tiny balance bought nothing",
    async (stamp) => {
      const detail = await open(read(TINY_BALANCE), stamp);
      expect(text(detail, "research-bar-decision")).toBe("Decision: enter");
      expect(text(detail, "research-bar-decision-note")).toBe(ENTER);
      expect(await within(detail).findByText("No fill is recorded on the next bar.")).toBe(nextBar(detail));
      expect(detail.textContent).not.toMatch(/buy fills at/i);
    },
  );

  it("shows the stop sale the run recorded when the stop sold before the scheduled exit", async () => {
    const detail = await open(read(STOP_BEFORE_EXIT), 4 * H);
    expect(text(detail, "research-bar-decision")).toBe("Decision: exit");
    expect(text(detail, "research-bar-decision-note")).toBe(EXIT);
    expect(detail.textContent).not.toMatch(/sell fills at/i);
    await within(detail).findByText(/^Recorded on the next bar:/);
    expect(nextBar(detail).textContent).toBe("Recorded on the next bar: sell 100.00000000 @ 98.80200 · fee 9.88 · stop");
    expect(nextBar(detail).title).toBe("sell 100.00000000 @ 98.80200 · fee 9.8802000000000 · stop");
  });

  it.each([
    { label: "the buy after an entry", stamp: 2 * H, fills: ENGINE_FILLS, legs: "buy 100.00000000 @ 110.2200 · fee 11.02" },
    { label: "the sale after an exit", stamp: 4 * H, fills: ENGINE_FILLS, legs: "sell 100.00000000 @ 111.7760 · fee 11.18" },
    {
      label: "a buy and its same-bar stop sale",
      stamp: 12 * H,
      fills: ENGINE_FILLS,
      legs: "buy 79.67810196 @ 125.2500 · fee 9.98; sell 79.67810196 @ 112.27500 · fee 8.95 · stop",
    },
    {
      // A stored file may hold both on one bar.
      label: "a sale and a buy on one bar",
      stamp: 2 * H,
      fills: { fills: { [3 * H]: [leg("sell", "112", "1", "0"), BUY] } },
      legs: "sell 1 @ 112 · fee 0.00; buy 100.00000000 @ 110.2200 · fee 11.02",
    },
  ])("lists every leg recorded on the next bar, in order: $label", async ({ stamp, fills, legs }) => {
    const detail = await open(read(fills), stamp);
    expect(await within(detail).findByText("Recorded on the next bar: " + legs)).toBe(nextBar(detail));
  });

  it("says the fills are being read, then shows what the read found, on one line", async () => {
    let finish!: (body: ResearchFills) => void;
    const detail = await open(vi.fn().mockReturnValue(new Promise((resolve) => { finish = resolve; })), 2 * H);
    const line = nextBar(detail);
    expect(line.textContent).toBe("Reading this run's fills for the next bar…");
    expect(text(detail, "research-bar-decision")).toBe("Decision: enter");
    await act(async () => finish(TINY_BALANCE));
    expect(nextBar(detail)).toBe(line);
    expect(line.textContent).toBe("No fill is recorded on the next bar.");
  });

  it.each([
    ["missing", read(null)],
    ["failed", vi.fn().mockRejectedValue(new Error("request failed: 503"))],
  ])("never says no fill when the run's fills are %s", async (_, fills) => {
    const detail = await open(fills, 2 * H);
    expect(text(detail, "research-bar-decision")).toBe("Decision: enter");
    expect(await within(detail).findByText("This run's fills are unavailable, so the next bar's fills are unknown."))
      .toBe(nextBar(detail));
    expect(detail.textContent).not.toMatch(/no fill is recorded/i);
  });

  it("cannot match the next bar's fills when that row has no time or shares one", async () => {
    const untimed = TRACE.map((bar, i) => (i === 3 ? { ...bar, bar_ts: undefined } : bar));
    const detail = await open(read(ENGINE_FILLS), 2 * H, untimed);
    expect(await within(detail).findByText("The next row has no time, so the run's fills cannot be matched to it."))
      .toBe(nextBar(detail));
    cleanup();

    const shared = [...TRACE, row(3, 99, "flat")];
    const repeated = await open(read(ENGINE_FILLS), 2 * H, shared);
    expect(await within(repeated).findByText(
      "Another row in this trace has the same time as the next row, so the run's fills cannot say which row they belong to.",
    )).toBe(nextBar(repeated));
  });

  it("adds nothing where no order is scheduled, including an entry on the last bar", async () => {
    render(<ResearchView client={client(read(ENGINE_FILLS))} openedJob={{ id: "job-next-bar" }} />);
    for (const [stamp, decision] of [[3 * H, "hold"], [5 * H, "stay flat"], [13 * H, "stay flat"], [15 * H, "stay flat"]] as const) {
      const detail = await select(stamp);
      expect(await within(detail).findByText("Decision: " + decision)).toBeDefined();
      expect(within(detail).queryByTestId("research-bar-next-fills")).toBeNull();
    }
    expect(text(screen.getByTestId("research-bar-detail"), "research-bar-decision-note")).toMatch(/no later bar/i);
  });

  it("reads the next bar after an entry on the first bar", async () => {
    const trace = [row(0, 110, "entry", 99), row(1, 115, "flat")];
    const detail = await open(read({ fills: { [H]: [BUY] } }), 0, trace);
    expect(text(detail, "research-bar-decision")).toBe("Decision: enter");
    expect(await within(detail).findByText("Recorded on the next bar: buy 100.00000000 @ 110.2200 · fee 11.02"))
      .toBe(nextBar(detail));
  });

  it("never shows the previous result's fills after another result opens", async () => {
    let finish!: (body: ResearchFills) => void;
    const getFills = vi.fn((job: string) => job === "first"
      ? Promise.resolve(ENGINE_FILLS)
      : new Promise<ResearchFills>((resolve) => { finish = resolve; }));
    const shared = client(getFills);
    const view = render(<ResearchView client={shared} openedJob={{ id: "first" }} />);
    const first = await select(2 * H);
    expect(await within(first).findByText("Recorded on the next bar: buy 100.00000000 @ 110.2200 · fee 11.02"))
      .toBe(nextBar(first));

    view.rerender(<ResearchView client={shared} openedJob={{ id: "second" }} />);
    // The new load drops the old selection before a row of its own is chosen.
    await waitFor(() => expect(screen.getByTestId("research-job-id").textContent).toContain("second"));
    await waitFor(() => expect(screen.queryByTestId("research-bar-detail")).toBeNull());
    const second = await select(2 * H);
    expect(nextBar(second).textContent).toBe("Reading this run's fills for the next bar…");
    await act(async () => finish(TINY_BALANCE));
    expect(nextBar(second).textContent).toBe("No fill is recorded on the next bar.");
    expect(getFills.mock.calls.map(([job]) => job)).toEqual(["first", "second"]);
  });
});
