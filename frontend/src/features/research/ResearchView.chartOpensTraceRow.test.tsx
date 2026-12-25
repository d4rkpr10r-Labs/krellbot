import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { FillLeg, ResearchFills } from "./client";

afterEach(cleanup);

// In-memory fakes of the loopback research API; no engine or venue runs.
function storedClient(
  trace: Array<Record<string, unknown>>,
  getFills?: (jobId: string) => Promise<ResearchFills | null>,
): ResearchClient {
  return {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({ legacy_receipt: {}, trace }),
    ...(getFills ? { getFills } : {}),
  };
}

const leg = (side: "buy" | "sell", price: string, qty: string, is_stop = false): FillLeg =>
  ({ side, price, qty, fee: "0", is_stop });

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

const pressed = (list: HTMLElement) =>
  within(list).queryAllByRole("button", { pressed: true }).map(row => row.textContent);

it("opens a marker's own trace row even when the list has not mounted it, and echoes the chart range", async () => {
  const getFills = vi.fn(async () => ({ fills: {
    "1901": [leg("buy", "100.05", "4"), leg("sell", "77.77", "4", true)],
  } }));
  const trace = Array.from({ length: 1000 }, (_, index) => ({
    bar_ts: 1000 + index, input: { close: 100 }, target: { reason: index === 900 ? "entry" : "flat" }, conditions: [],
  }));
  render(<ResearchView client={storedClient(trace, getFills)} openedJob={{ id: "zoom" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  expect(screen.getByTestId("research-result-context-zoom").textContent).toBe("0–999");
  fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: "899" } });
  expect(screen.getByTestId("research-result-context-zoom").textContent).toBe("899–999");
  expect(within(list).queryByRole("button", { name: "1900" })).toBeNull();
  expect(getFills).not.toHaveBeenCalled();

  fireEvent.click(screen.getByTestId("research-price-trade-marker-buy"));
  expect(list.scrollTop).toBeGreaterThan(0);
  expect(pressed(list)).toEqual(["1900"]);
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("1900");

  // Opening a chart marker asks for the fill overlay.
  const stop = await screen.findByTestId("research-price-fill-stop");
  expect(stop.textContent).toBe("Simulated stop sale · 4 at 77.77");
  expect(screen.getByTestId("research-price-fill-buy").textContent).toBe("Simulated buy fill · 4 at 100.05");
  fireEvent.click(stop);
  expect(pressed(list)).toEqual(["1901"]);
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("77.77");

  // Scrolled away, the same marker brings its row back.
  list.scrollTop = 0;
  fireEvent.scroll(list);
  expect(within(list).queryByRole("button", { name: "1901" })).toBeNull();
  fireEvent.click(stop);
  expect(pressed(list)).toEqual(["1901"]);

  fireEvent.change(screen.getByRole("slider", { name: "End bar" }), { target: { value: "900" } });
  expect(screen.getByTestId("research-result-context-zoom").textContent).toBe("899–900");
  expect(screen.queryByTestId("research-price-fill-stop")).toBeNull();
  expect(getFills).toHaveBeenCalledTimes(1);
});

it("keeps an undated decision apart from a dated bar with the same number, in the chart and the list", async () => {
  const trace = [
    { bar_ts: 1, input: { close: 40 }, target: { reason: "entry" }, conditions: [] },
    { input: { close: 77 }, target: { reason: "entry" }, conditions: [] },
    { bar_ts: 3, input: { close: 50 }, target: { reason: "flat" }, conditions: [] },
  ];
  render(<ResearchView client={storedClient(trace)} openedJob={{ id: "mixed" }} />);
  const markers = await screen.findAllByTestId("research-price-trade-marker-buy");
  expect(markers).toHaveLength(2);
  const list = screen.getByTestId("research-trace-scroll");
  const [dated, undated] = within(list).getAllByRole("button", { name: "1" });
  fireEvent.click(markers[1]);
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: 77");
  expect(undated.getAttribute("aria-pressed")).toBe("true");
  expect(pressed(list)).toHaveLength(1);
  fireEvent.click(dated);
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: 40");
  expect(dated.getAttribute("aria-pressed")).toBe("true");
  expect(pressed(list)).toHaveLength(1);
  fireEvent.click(undated);
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: 77");
  expect(pressed(list)).toHaveLength(1);
});

const fourBars = [
  { bar_ts: 1000, input: { close: 10 }, target: { reason: "entry" }, conditions: [] },
  { bar_ts: 2000, input: { close: 11 }, target: { reason: "flat" }, conditions: [] },
  { bar_ts: 3000, input: { close: 12 }, target: { reason: "exit" }, conditions: [] },
  { bar_ts: 4000, input: { close: 13 }, target: { reason: "flat" }, conditions: [] },
];
const fourBarFills = { "2000": [leg("buy", "10.5", "1")], "4000": [leg("sell", "12.5", "1")] };

it("leaves the chart unchanged when fills for a selected trace row arrive late, until fill markers are shown", async () => {
  const read = deferred<ResearchFills>();
  const getFills = vi.fn(() => read.promise);
  render(<ResearchView client={storedClient(fourBars, getFills)} openedJob={{ id: "late-row" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  const chart = screen.getByTestId("research-price-with-trades");
  fireEvent.click(within(list).getByRole("button", { name: "2000" }));
  const before = chart.innerHTML;
  expect(getFills).toHaveBeenCalledTimes(1);
  await act(async () => { read.resolve({ fills: fourBarFills }); await read.promise; });
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("10.5");
  expect(chart.innerHTML).toBe(before);
  fireEvent.click(screen.getByRole("button", { name: "Show fill markers" }));
  expect(screen.getByTestId("research-price-fill-buy").textContent).toBe("Simulated buy fill · 1 at 10.5");
  expect(screen.getByTestId("research-price-fill-sell").textContent).toBe("Simulated sell fill · 1 at 12.5");
  expect(pressed(list)).toEqual(["2000"]);
  fireEvent.click(screen.getByRole("button", { name: "Hide fill markers" }));
  expect(chart.innerHTML).toBe(before);
  expect(pressed(list)).toEqual(["2000"]);
  expect(getFills).toHaveBeenCalledTimes(1);
});

it("keeps the marker a chart open chose when the fills it asked for arrive late", async () => {
  const read = deferred<ResearchFills>();
  render(<ResearchView client={storedClient(fourBars, () => read.promise)} openedJob={{ id: "late-marker" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  fireEvent.click(await screen.findByTestId("research-price-trade-marker-sell"));
  expect(screen.getByRole("button", { name: "Open bar 2 · Exit signal" })).toBeDefined();
  expect(screen.getByText("2 of 2")).toBeDefined();
  const chart = screen.getByTestId("research-price-with-trades");
  expect(within(chart).getByRole("status").textContent).toBe("Reading fills…");
  await act(async () => { read.resolve({ fills: fourBarFills }); await read.promise; });
  // A fill now comes before it, but the slider still names the same marker.
  expect(screen.getByTestId("research-price-fill-buy")).toBeDefined();
  expect(screen.getByRole("button", { name: "Open bar 2 · Exit signal" })).toBeDefined();
  expect(screen.getByText("3 of 4")).toBeDefined();
  expect(pressed(list)).toEqual(["3000"]);
});
