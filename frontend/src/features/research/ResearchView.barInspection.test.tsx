/**
 * Inspect bar and fills: the selected trace row's UTC start, open and close,
 * and each simulated fill's exact wire digits with units, read by keyboard or
 * touch instead of a hover title (ADR 1129). In-memory fakes of the loopback
 * research API; synthetic bars, never market data.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { ResearchFills } from "./client";

afterEach(cleanup);

const name = "Inspect bar and fills";
const recordedOn =
  "Each fill is listed on the bar the run recorded it on, which can be later than the bar whose rule fired. " +
  "The record does not link a fill to a rule.";
const buy = { side: "buy" as const, price: "21.00000000005", qty: "0.002300", fee: "0.0001932000001", is_stop: false };
const sell = { side: "sell" as const, price: "14.1250", qty: "0.002300", fee: "0.00012995", is_stop: true };

type Row = { bar_ts?: unknown; input?: Record<string, unknown>; target: Record<string, unknown> };

function bars(opening: unknown): Row[] {
  return [
    { bar_ts: 1000, input: { open: 19, close: 20 }, target: { reason: "entry", long: true, stop_price: 16.75 } },
    { bar_ts: 2000, input: { ts_ms: 2000, open: opening, close: 22 }, target: { reason: "flat" } },
    { bar_ts: 3000, input: { ts_ms: 3000, open: 14.25, close: 15 }, target: { reason: "flat" } },
  ];
}

function fakeClient(pair: string, trace: Row[], getFills: ResearchClient["getFills"], venue: string): ResearchClient {
  // One result object for every read, as a caching client would answer.
  const result = { legacy_receipt: { venue, pair }, trace };
  return {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(), getFills,
    getResult: async () => result,
  };
}

async function saved(pair: string, trace: Row[], getFills: ResearchClient["getFills"], venue = "coinbase") {
  render(<ResearchView client={fakeClient(pair, trace, getFills, venue)} openedJob={{ id: "saved" }} />);
  await screen.findByTestId("research-trace-scroll");
  expect(screen.queryByRole("button", { name })).toBeNull();
}

/** The first trace row with this time: a press on it opens the first row that carries it. */
function row(stamp: string): HTMLElement {
  return within(screen.getByTestId("research-trace-scroll")).getAllByRole("button", { name: stamp })[0];
}

function select(stamp: string): void {
  fireEvent.click(row(stamp));
}

/** Open the selected bar's panel, which starts closed with nothing in it. */
function inspect() {
  const detail = within(screen.getByTestId("research-bar-detail"));
  const button = detail.getByRole("button", { name });
  expect(button.getAttribute("aria-expanded")).toBe("false");
  expect(detail.queryByRole("region", { name })).toBeNull();
  fireEvent.click(button);
  expect(button.getAttribute("aria-expanded")).toBe("true");
  return within(detail.getByRole("region", { name }));
}

const value = (panel: ReturnType<typeof inspect>, term: string) =>
  panel.getAllByText(term).map(node => node.nextElementSibling?.textContent);

it("reads the bar's UTC start, open and close apart from each fill's exact digits and units, and closes on another bar", async () => {
  const read = vi.fn().mockResolvedValue({ fills: { 2000: [buy], 3000: [sell] } });
  await saved("ETH-USDC", bars("20.99999999995"), read);
  expect(read).not.toHaveBeenCalled();
  select("2000");
  await screen.findByTestId("research-bar-fill");
  const entry = inspect();
  expect(entry.getByText("1970-01-01T00:00:02.000Z").getAttribute("datetime")).toBe("1970-01-01T00:00:02.000Z");
  expect(value(entry, "Open")).toEqual(["20.99999999995 USDC"]);
  expect(value(entry, "Close")).toEqual(["22 USDC"]);
  // The stop resting since the buy, set from the close before it.
  expect(value(entry, "Stop")).toEqual(["16.75 USDC"]);
  expect(value(entry, "Simulated fill 1")).toEqual(["buy"]);
  expect(value(entry, "Quantity")).toEqual(["0.002300 ETH"]);
  expect(value(entry, "Fill price")).toEqual(["21.00000000005 USDC"]);
  expect(value(entry, "Fee")).toEqual(["0.0001932000001 USDC"]);
  expect(entry.getByText(recordedOn)).toBeDefined();

  // Focus stays on the trace row; the panel closes and holds the new bar's values only.
  row("3000").focus();
  select("3000");
  expect(document.activeElement).toBe(row("3000"));
  const exit = inspect();
  expect(value(exit, "Open")).toEqual(["14.25 USDC"]);
  expect(value(exit, "Stop")).toEqual(["16.75 USDC"]);
  expect(value(exit, "Simulated fill 1")).toEqual(["sell · stop"]);
  expect(value(exit, "Fill price")).toEqual(["14.1250 USDC"]);
  expect(value(exit, "Fee")).toEqual(["0.00012995 USDC"]);
  expect(exit.queryByText("0.0001932000001 USDC")).toBeNull();
  expect(read).toHaveBeenCalledTimes(1);
});

it("lists two fills on one bar in wire order with the saved pair's quote", async () => {
  await saved("SOLUSD", bars(20), vi.fn().mockResolvedValue({ fills: { 2000: [buy, sell] } }));
  select("2000");
  await screen.findByText("Decision: stay flat");
  const panel = inspect();
  expect(value(panel, "Fee")).toEqual(["0.0001932000001 USD", "0.00012995 USD"]);
  expect(value(panel, "Stop")).toEqual(["16.75 USD"]);
  expect(value(panel, "Quantity")).toEqual(["0.002300 SOL", "0.002300 SOL"]);
});

it.each([undefined, "n/a", Infinity])("never infers a missing open (%s) and never reads unavailable fills as none", async open => {
  await saved("", bars(open), vi.fn().mockResolvedValue(null));
  select("2000");
  await screen.findByText("Decision: unavailable");
  const panel = inspect();
  expect(value(panel, "Open")).toEqual(["unknown"]);
  expect(value(panel, "Close")).toEqual(["22 (unit unknown)"]);
  expect(panel.getByText("This run's fills are unavailable, so no exact fill is shown.")).toBeDefined();
  expect(panel.queryByText("No fill is recorded on this bar.")).toBeNull();
  expect(panel.queryByText("Fee")).toBeNull();
});

it("tells a bar the run recorded no fill on from a read that is still running", async () => {
  let finish!: (fills: ResearchFills) => void;
  await saved("ETH-USD", bars(21), vi.fn(() => new Promise<ResearchFills>(resolve => { finish = resolve; })));
  select("2000");
  const panel = inspect();
  const toggle = screen.getByRole("button", { name });
  toggle.focus();
  expect(panel.getByText("Reading this run's fills…")).toBeDefined();
  expect(panel.queryByText("No fill is recorded on this bar.")).toBeNull();
  // The answer fills the open panel in place: it stays open and keeps focus.
  await act(async () => { finish({ fills: { 3000: [sell] } }); });
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(document.activeElement).toBe(toggle);
  expect(panel.getByText("No fill is recorded on this bar.")).toBeDefined();
  expect(panel.getByText(recordedOn)).toBeDefined();
  // Flat with no position: the bar has no stop to show.
  expect(panel.queryByText("Stop")).toBeNull();
});

it("never lists fills filed under a time that another trace row repeats", async () => {
  const trace = bars(21);
  trace.push({ bar_ts: 2000, input: { ts_ms: 2000, open: 30, close: 31 }, target: { reason: "flat" } });
  await saved("ETH-USD", trace, vi.fn().mockResolvedValue({ fills: { 2000: [buy] } }));
  select("2000");
  await screen.findByTestId("research-bar-fill");
  const panel = inspect();
  expect(value(panel, "Open")).toEqual(["21 USD"]);
  expect(
    panel.getByText("Another row in this trace has the same time, so the run's fills cannot say which row they belong to."),
  ).toBeDefined();
  expect(panel.queryByText("21.00000000005 USD")).toBeNull();
  expect(panel.queryByText("Fee")).toBeNull();
});

it("never shows a replaced result's late fills in the open panel", async () => {
  let finish!: (fills: ResearchFills) => void;
  const late = new Promise<ResearchFills>(resolve => { finish = resolve; });
  const getFills = vi.fn().mockReturnValueOnce(late).mockResolvedValue(null);
  await saved("ETH-USD", bars(21), getFills);
  select("2000");
  expect(inspect().getByText("Reading this run's fills…")).toBeDefined();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^load result$/i })); });
  expect(screen.queryByTestId("research-bar-detail")).toBeNull();
  select("2000");
  const panel = inspect();
  await act(async () => { finish({ fills: { 2000: [buy] } }); });
  expect(getFills).toHaveBeenCalledTimes(2);
  expect(panel.getByText("This run's fills are unavailable, so no exact fill is shown.")).toBeDefined();
  expect(panel.queryByText("21.00000000005 USD")).toBeNull();
});

it("renders the exact values only once opened and keeps that text while the same bar stays selected", async () => {
  const getFills = vi.fn(async () => ({ fills: {
    "2000": [{ side: "buy" as const, qty: "0.20", price: "19.99", fee: "0.000001234500", is_stop: false }],
  } }));
  await saved("ETH-USDC", [
    { bar_ts: 1000, input: { close: 19 }, target: { reason: "entry", long: true } },
    { bar_ts: 2000, input: { open: "19.9876543210123", close: 21 }, target: { reason: "flat" } },
    { bar_ts: 3000, input: { open: "23.00400", close: 24 }, target: { reason: "flat" } },
  ], getFills);
  select("2000");
  await screen.findByTestId("research-bar-fill");
  expect(screen.getByText("close: 21")).toBeDefined();
  const toggle = screen.getByRole("button", { name });
  const body = document.getElementById(toggle.getAttribute("aria-controls")!)!;
  expect(body.childElementCount).toBe(0);
  expect(body.hidden).toBe(true);

  toggle.focus();
  fireEvent.click(toggle);
  expect(document.activeElement).toBe(toggle);
  expect(screen.getByRole("region", { name })).toBe(body);
  const price = within(body).getByText("19.9876543210123 USDC");
  expect(within(body).getByText("0.000001234500 USDC")).toBeDefined();
  fireEvent.click(toggle);
  expect(body.hidden).toBe(true);
  fireEvent.click(toggle);
  expect(within(body).getByText("19.9876543210123 USDC")).toBe(price);

  select("3000");
  expect(body.isConnected).toBe(false);
  const second = screen.getByRole("button", { name });
  expect(second.getAttribute("aria-expanded")).toBe("false");
  expect(document.getElementById(second.getAttribute("aria-controls")!)!.childElementCount).toBe(0);
  fireEvent.click(second);
  expect(within(screen.getByRole("region", { name })).getByText("23.00400 USDC")).toBeDefined();
  expect(getFills).toHaveBeenCalledTimes(1);
});

// Units only where the saved pair settles them, as `read_market` in
// application/research_portfolio.py refuses a bare symbol that reads two ways.
it.each([
  ["coinbase", "ETH-USD", "ETH", "USD"],
  ["kraken", "XBTUSD", "BTC", "USD"],
  ["kraken", "XXBTZUSD", "BTC", "USD"],
  ["binance", "BTCUSDT", "BTC", "USDT"],
  ["binance", "ETHFDUSD", null, null],
  ["binance", "ETHTUSD", null, null],
  ["kraken", "XETHZUSD", null, null],
  ["kraken", "XBTZUSD", null, null],
  ["kraken", "ETHEUR", null, null],
  ["kraken", "SHIBUSD", null, null],
  ["kraken", "AI16ZUSD", null, null],
])("on %s names units for %s only when one reading fits (%s/%s)", async (venue, pair, base, quote) => {
  await saved(pair, bars(20), vi.fn().mockResolvedValue({ fills: { 2000: [buy] } }), venue);
  select("2000");
  await screen.findByTestId("research-bar-fill");
  const panel = inspect();
  expect(value(panel, "Quantity")).toEqual([`0.002300 ${base ?? "(unit unknown)"}`]);
  expect(value(panel, "Fill price")).toEqual([`21.00000000005 ${quote ?? "(unit unknown)"}`]);
  expect(value(panel, "Open")).toEqual([`20 ${quote ?? "(unit unknown)"}`]);
});

it("never reads a candle stamped with another time, or a time that is not a whole millisecond", async () => {
  await saved("ETH-USD", [
    { bar_ts: 1000, input: { ts_ms: 1000, open: 19, close: 20 }, target: { reason: "flat" } },
    { bar_ts: 2000, input: { ts_ms: 1999, open: 21, close: 22 }, target: { reason: "flat" } },
    { bar_ts: 3000.5, input: { open: 23, close: 24 }, target: { reason: "flat" } },
  ], vi.fn().mockResolvedValue({ fills: {} }));
  select("2000");
  let panel = inspect();
  expect(value(panel, "Bar start (UTC)")).toEqual(["1970-01-01T00:00:02.000Z"]);
  expect(value(panel, "Open")).toEqual(["unknown"]);
  expect(value(panel, "Close")).toEqual(["unknown"]);
  select("3000.5");
  panel = inspect();
  expect(value(panel, "Bar start (UTC)")).toEqual(["unknown"]);
  expect(value(panel, "Open")).toEqual(["23 USD"]);
});

it("says the fills cannot be matched to a row without a time, even once they are read", async () => {
  const trace = bars(21);
  trace[1] = { input: { open: 21, close: 22 }, target: { reason: "flat" } };
  const read = vi.fn().mockResolvedValue({ fills: { 3000: [sell] } });
  await saved("ETH-USD", trace, read);
  select("1");
  await screen.findByText("Decision: unavailable");
  const panel = inspect();
  expect(value(panel, "Bar start (UTC)")).toEqual(["unknown"]);
  expect(panel.getByText("This row has no time, so the run's fills cannot be matched to it.")).toBeDefined();
  expect(panel.queryByText("This run's fills are unavailable, so no exact fill is shown.")).toBeNull();
  expect(read).toHaveBeenCalledTimes(1);
});

it("shows a stop's recorded digits, exponent and all, beside the rounded summary", async () => {
  const trace = bars(21);
  trace[0].target = { reason: "entry", long: true, stop_price: 1e-9 };
  await saved("ETH-USD", trace, vi.fn().mockResolvedValue({ fills: {} }));
  select("1000");
  expect(screen.getByTestId("research-bar-stop").textContent).toBe(
    "Stop price: under 0.00000001 (set from this bar's close)",
  );
  expect(value(inspect(), "Stop")).toEqual(["1e-9 USD"]);
});
