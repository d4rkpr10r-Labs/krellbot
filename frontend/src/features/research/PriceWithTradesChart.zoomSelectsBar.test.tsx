import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  PriceWithTradesChart,
  readFillMarkers,
  readPriceSeries,
  readTradeMarkers,
  type TradeMarker,
} from "./PriceWithTradesChart";
import type { FillLeg } from "./client";

afterEach(cleanup);

const leg = (side: "buy" | "sell", price: string, qty: string, is_stop = false): FillLeg =>
  ({ side, price, qty, fee: "0", is_stop });

const linePoints = () =>
  screen.getByTestId("research-price-with-trades-line").getAttribute("points")!.split(" ");

it("zooms to an inclusive start and end bar on native sliders and resets to every bar", () => {
  const series = Array.from({ length: 20 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 + index }));
  const markers: TradeMarker[] = [2, 11].map(i => ({ ...series[i], side: "buy", source: "trace.target" }));
  render(<PriceWithTradesChart series={series} markers={markers} />);
  const start = screen.getByRole("slider", { name: "Start bar" });
  const end = screen.getByRole("slider", { name: "End bar" });
  fireEvent.change(start, { target: { value: "10" } });
  fireEvent.change(end, { target: { value: "12" } });
  expect(screen.getByText("Bars 10–12")).toBeDefined();
  const points = linePoints();
  expect(points).toHaveLength(3);
  expect(points[0]).toMatch(/^52\.00,/);
  expect(points[2]).toMatch(/^628\.00,/);
  expect(screen.getAllByTestId("research-price-trade-marker-buy").map(path => path.getAttribute("data-bar-ts")))
    .toEqual(["1011"]);
  // The start never passes the end, and the end never falls below the start.
  fireEvent.change(start, { target: { value: "15" } });
  expect(screen.getByText("Bars 12–12")).toBeDefined();
  fireEvent.change(end, { target: { value: "3" } });
  expect(screen.getByText("Bars 12–12")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
  expect(screen.getByText("Bars 0–19")).toBeDefined();
  expect(linePoints()).toHaveLength(20);
  expect(screen.getAllByTestId("research-price-trade-marker-buy")).toHaveLength(2);
});

it("opens the bar of a clicked marker, and of the marker the slider names on Enter or Open", () => {
  const series = Array.from({ length: 20 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 }));
  const markers: TradeMarker[] = [
    { ...series[2], side: "buy", source: "trace.target" },
    { ...series[11], side: "sell", source: "trace.target" },
    { ...series[11], side: "buy", source: "receipt.trades" },
  ];
  const onOpenBar = vi.fn();
  render(<PriceWithTradesChart series={series} markers={markers} onOpenBar={onOpenBar} />);
  fireEvent.click(screen.getByTestId("research-price-trade-marker-sell"));
  expect(onOpenBar).toHaveBeenLastCalledWith(11);
  // The slider follows the marker the pointer opened.
  expect(screen.getByRole("button", { name: "Open bar 11 · Exit signal" })).toBeDefined();
  expect(screen.getByText("2 of 3")).toBeDefined();
  const slider = screen.getByRole("slider", { name: "Marker" });
  fireEvent.change(slider, { target: { value: "0" } });
  expect(slider.getAttribute("aria-valuetext")).toBe("1 of 3: Entry signal, bar 2");
  fireEvent.keyDown(slider, { key: "Enter" });
  expect(onOpenBar).toHaveBeenLastCalledWith(2);
  fireEvent.change(slider, { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Open bar 11 · Buy receipt at bar close · fill price unknown" }));
  expect(onOpenBar).toHaveBeenCalledTimes(3);
  expect(onOpenBar).toHaveBeenLastCalledWith(11);
  // One slider and one button reach every marker: no marker is its own tab stop.
  expect(screen.getByTestId("research-price-with-trades-svg").querySelectorAll("[tabindex]")).toHaveLength(0);
});

it("draws each simulated fill at its exact price apart from the signal close, a buy and its stop sale on one bar included", () => {
  const trace = [
    { bar_ts: 1000, input: { close: 100 }, target: { reason: "entry" } },
    { bar_ts: 2000, input: { close: 101 }, target: { reason: "flat" } },
    { bar_ts: 3000, input: { close: 99 }, target: { reason: "flat" } },
  ];
  const series = readPriceSeries(trace);
  const fills = readFillMarkers(trace, { "2000": [leg("buy", "100.05", "4"), leg("sell", "77.77", "4", true)] });
  render(<PriceWithTradesChart series={series} markers={readTradeMarkers({}, trace, series)} fills={fills} />);
  const buy = screen.getByTestId("research-price-fill-buy");
  const stop = screen.getByTestId("research-price-fill-stop");
  expect(buy.textContent).toBe("Simulated buy fill · 4 at 100.05");
  expect(stop.textContent).toBe("Simulated stop sale · 4 at 77.77");
  expect(stop.getAttribute("data-shared")).toBe("true");
  expect(buy.getAttribute("data-shared")).toBeNull();
  // Both squares sit on bar 1 at their own prices, not at its close of 101.
  const centre = (path: HTMLElement) => {
    const [, x, y] = path.getAttribute("d")!.match(/^M (\S+) (\S+)/)!;
    return [Number(x) + 4, Number(y) + 4];
  };
  const yAt = (value: number) => 16 + ((101 - value) / (101 - 77.77)) * 156;
  expect(centre(buy)[0]).toBeCloseTo(52 + 288);
  expect(centre(stop)[0]).toBeCloseTo(52 + 288);
  expect(centre(buy)[1]).toBeCloseTo(yAt(100.05));
  expect(centre(stop)[1]).toBeCloseTo(yAt(77.77));
  expect(screen.getByTestId("research-price-trade-marker-buy").getAttribute("data-bar-ts")).toBe("1000");
  expect(screen.getByRole("img").getAttribute("aria-label")).toBe(
    "Price and signals, 3 bars, 1 entry signal, 0 exit signals, 0 receipt markers, 2 simulated fills",
  );
  expect(screen.getByTestId("research-price-with-trades").textContent).toContain(
    "markers from trace.target / receipt.trades · squares from the run's simulated fills",
  );
});

it("never joins a fill, a receipt or a shared outline to a bar without a time by its array position", () => {
  // Row 1 has no time and sits at position 1, the number row 0 carries as its
  // timestamp. Row 2 has no time and sits at position 2.
  const trace = [
    { bar_ts: 1, input: { close: 10 }, target: { reason: "flat" } },
    { input: { close: 11 }, target: { reason: "entry" } },
    { input: { close: 12 }, target: { reason: "flat" } },
  ];
  const series = readPriceSeries(trace);
  const byBar = { "1": [leg("buy", "10.5", "1")], "2": [leg("sell", "12.5", "1")] };
  expect(readFillMarkers(trace, byBar).map(fill => [fill.index, fill.leg.price])).toEqual([[0, "10.5"]]);
  const receipt = { trades: [{ side: "buy", bar_ts: 2 }, { side: "buy", bar_ts: 1 }] };
  const markers = readTradeMarkers(receipt, trace, series);
  expect(markers).toEqual([
    { barTs: 1, close: 10, side: "buy", index: 0, source: "receipt.trades" },
    { barTs: 1, close: 11, side: "buy", index: 1, source: "trace.target", indexOnly: true },
  ]);
  render(<PriceWithTradesChart series={series} markers={markers} />);
  const [diamond] = screen.getAllByTestId("research-price-trade-marker-buy")
    .filter(path => path.textContent!.includes("receipt"));
  // The entry signal is on another bar, so the receipt is a solid diamond.
  expect(diamond.getAttribute("data-shared")).toBeNull();
});

it("joins a fill to the same row as a receipt when two rows share a time", () => {
  const trace = [
    { bar_ts: 5, input: { close: 10 } },
    { bar_ts: 5, input: { close: 11 } },
  ];
  const series = readPriceSeries(trace);
  const [receipt] = readTradeMarkers({ trades: [{ side: "sell", bar_ts: 5 }] }, trace, series);
  const [fill] = readFillMarkers(trace, { "5": [leg("sell", "10.75", "2")] });
  expect([receipt.index, fill.index]).toEqual([1, 1]);
});

it("keeps drawn nodes bounded on several thousand bars while the slider reaches every event", () => {
  const draw = (length: number) => {
    const trace = Array.from({ length }, (_, i) => ({
      bar_ts: 10_000 + i, input: { close: 10 + (i % 7) }, target: { reason: i % 2 ? "exit" : "entry" },
    }));
    const byBar = Object.fromEntries(trace.filter((_, i) => i % 3 === 1).map(bar =>
      [String(bar.bar_ts), [leg("buy", "12.25", "1"), leg("sell", "9.75", "1", true)]]));
    const receipt = { trades: trace.filter((_, i) => i % 5 === 0).map(bar => ({ side: "buy", bar_ts: bar.bar_ts })) };
    const series = readPriceSeries(trace);
    const markers = readTradeMarkers(receipt, trace, series);
    const fills = readFillMarkers(trace, byBar);
    const onOpenBar = vi.fn();
    render(<PriceWithTradesChart series={series} markers={markers} fills={fills} onOpenBar={onOpenBar} />);
    const section = screen.getByTestId("research-price-with-trades");
    const nodes = section.querySelectorAll("*").length;
    const stamps = [...section.querySelectorAll("path[data-bar-ts]")]
      .reduce((sum, path) => sum + path.getAttribute("data-bar-ts")!.split(" ").length, 0);
    const events = markers.length + fills.length;
    const slider = screen.getByRole("slider", { name: "Marker" });
    expect(slider.getAttribute("max")).toBe(String(events - 1));
    fireEvent.change(slider, { target: { value: String(events - 1) } });
    fireEvent.keyDown(slider, { key: "Enter" });
    expect(onOpenBar).toHaveBeenLastCalledWith(length - 1);
    cleanup();
    return { nodes, stamps, events };
  };
  const small = draw(3_000);
  const large = draw(12_000);
  expect(large.events).toBeGreaterThan(small.events * 3);
  // Every event keeps its own subpath and bar, but the node count does not
  // grow with the history.
  expect(small.stamps).toBe(small.events);
  expect(large.stamps).toBe(large.events);
  expect(small.nodes).toBeLessThan(1_500);
  expect(large.nodes).toBeLessThanOrEqual(small.nodes);
});
