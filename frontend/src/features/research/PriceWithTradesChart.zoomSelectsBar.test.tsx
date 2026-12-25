import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  PriceWithTradesChart,
  placeFills,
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
  const fills = placeFills(trace, { "2000": [leg("buy", "100.05", "4"), leg("sell", "77.77", "4", true)] });
  render(<PriceWithTradesChart series={series} markers={readTradeMarkers({}, trace, series)} fills={fills} />);
  const buy = screen.getByTestId("research-price-fill-buy");
  const stop = screen.getByTestId("research-price-fill-stop");
  expect(buy.textContent).toBe("Simulated buy fill · 4 at 100.05");
  expect(stop.textContent).toBe("Simulated stop sale · 4 at 77.77");
  expect(stop.getAttribute("data-shared")).toBe("true");
  expect(buy.getAttribute("data-shared")).toBeNull();
  // Both squares sit on bar 1 at their own prices, not at its close of 101.
  // A buy's square starts at its lower left corner, a sell's at its upper left.
  const centre = (path: HTMLElement) => {
    const [, x, y, up] = path.getAttribute("d")!.match(/^M (\S+) (\S+) v(-?)8/)!;
    return [Number(x) + 4, Number(y) + (up ? -4 : 4)];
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
  expect(placeFills(trace, byBar).markers.map(fill => [fill.index, fill.leg.price])).toEqual([[0, "10.5"]]);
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

it("places a fill only on the one row with its numeric time, and counts every fill it cannot place", () => {
  const trace = [
    { bar_ts: 5, input: { close: 10 } },
    { bar_ts: 5, input: { close: 11 } },
    { bar_ts: 6, input: { close: 12 } },
    { bar_ts: "7", input: { close: 13 } },
  ];
  const placement = placeFills(trace, {
    "5": [leg("sell", "10.75", "2")],
    "6": [leg("buy", "12.5", "1"), leg("buy", "not a price", "1")],
    "7": [leg("sell", "13.5", "1")],
    "9": [leg("sell", "14", "1")],
  });
  expect(placement.markers.map(fill => [fill.index, fill.leg.price])).toEqual([[2, "12.5"]]);
  expect(placement).toMatchObject({ total: 5, repeated: 1, unmatched: 2, unreadable: 1 });
  expect(placeFills(trace, {})).toEqual({ markers: [], total: 0, repeated: 0, unmatched: 0, unreadable: 0 });
});

it("keeps one mounted status for the fill overlay and one for the bar a marker opened", () => {
  const series = Array.from({ length: 5 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 }));
  const markers: TradeMarker[] = [{ ...series[3], side: "sell", source: "trace.target" }];
  const onOpenBar = vi.fn();
  const { rerender } = render(<PriceWithTradesChart series={series} markers={markers} onOpenBar={onOpenBar} />);
  const fillStatus = screen.getByTestId("research-price-fill-status");
  const opened = screen.getByTestId("research-price-opened");
  expect([fillStatus.getAttribute("role"), fillStatus.textContent]).toEqual(["status", ""]);
  expect([opened.getAttribute("role"), opened.textContent]).toEqual(["status", ""]);
  fireEvent.click(screen.getByTestId("research-price-trade-marker-sell"));
  expect(opened.textContent).toBe("Bar 3 opened in the trace list: Exit signal.");
  rerender(
    <PriceWithTradesChart series={series} markers={markers} onOpenBar={onOpenBar} fillOverlay="reading" onToggleFills={vi.fn()} />,
  );
  // The same live regions change their text, so assistive technology reads it.
  expect(screen.getByTestId("research-price-fill-status")).toBe(fillStatus);
  expect(fillStatus.textContent).toBe("Reading fills…");
  expect(screen.getByTestId("research-price-opened")).toBe(opened);
});

it("keeps Reset zoom focusable after it resets, and does nothing while there is no zoom", () => {
  const series = Array.from({ length: 5 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 }));
  const onVisibleRangeChange = vi.fn();
  render(<PriceWithTradesChart series={series} markers={[]} onVisibleRangeChange={onVisibleRangeChange} />);
  const reset = screen.getByRole("button", { name: "Reset zoom" });
  expect(reset.hasAttribute("disabled")).toBe(false);
  expect(reset.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(reset);
  expect(onVisibleRangeChange).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: "2" } });
  expect(reset.getAttribute("aria-disabled")).toBe("false");
  reset.focus();
  fireEvent.click(reset);
  expect(onVisibleRangeChange).toHaveBeenLastCalledWith(null);
  expect(reset.hasAttribute("disabled")).toBe(false);
  expect(reset.getAttribute("aria-disabled")).toBe("true");
  expect(document.activeElement).toBe(reset);
});

it("rings the marker the slider names outside a shared diamond, over a dark halo", () => {
  const series = Array.from({ length: 5 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 + index }));
  const markers: TradeMarker[] = [
    { ...series[2], side: "buy", source: "trace.target" },
    { ...series[2], side: "buy", source: "receipt.trades" },
  ];
  render(<PriceWithTradesChart series={series} markers={markers} onOpenBar={vi.fn()} />);
  fireEvent.click(screen.getAllByTestId("research-price-trade-marker-buy")[1]);
  const ring = screen.getByTestId("research-price-current-marker");
  const halo = screen.getByTestId("research-price-current-halo");
  // The hollow diamond reaches 11 units from its centre.
  expect(Number(ring.getAttribute("r"))).toBeGreaterThan(11 + 1);
  expect([halo.getAttribute("cx"), halo.getAttribute("cy"), halo.getAttribute("r")])
    .toEqual([ring.getAttribute("cx"), ring.getAttribute("cy"), ring.getAttribute("r")]);
  // The halo is drawn first, so the ring sits on top of it.
  expect(halo.compareDocumentPosition(ring) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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
    const fills = placeFills(trace, byBar);
    const onOpenBar = vi.fn();
    render(<PriceWithTradesChart series={series} markers={markers} fills={fills} onOpenBar={onOpenBar} />);
    const section = screen.getByTestId("research-price-with-trades");
    const nodes = section.querySelectorAll("*").length;
    const stamps = [...section.querySelectorAll("path[data-bar-ts]")]
      .reduce((sum, path) => sum + path.getAttribute("data-bar-ts")!.split(" ").length, 0);
    const events = markers.length + fills.markers.length;
    // Dense batches keep each fill's side in its outline: a point on top or underneath.
    // Every stop fill here is a sale.
    const cues = [["buy", "v-8 l4 -5 4 5 v8Z"], ["stop", "v8 l4 5 4 -5 v-8Z"]] as const;
    for (const [kind, cue] of cues) {
      const paths = section.querySelectorAll(`path[data-testid="research-price-fill-${kind}"]`);
      expect(paths.length).toBeGreaterThan(0);
      for (const path of paths) {
        const subpaths = path.getAttribute("d")!.split(" M ").map(part => part.replace(/^M /, ""));
        expect(subpaths.every(part => part.endsWith(cue))).toBe(true);
      }
    }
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

it("draws 100,000 bars with a simulated fill on every bar and labels the axis without exhausting the stack", () => {
  // 100,000 closes and 100,000 fill prices: far more values than one call may take as arguments.
  const length = 100_000;
  const trace = Array.from({ length }, (_, i) => ({ bar_ts: 1_000_000 + i * 60_000, input: { close: 100 + (i % 13) * 0.25 } }));
  const byBar = Object.fromEntries(trace.map((bar, i) => [String(bar.bar_ts), [leg(i % 2 ? "sell" : "buy", "100.5", "1")]]));
  const series = readPriceSeries(trace);
  render(<PriceWithTradesChart series={series} markers={[]} fills={placeFills(trace, byBar)} />);
  expect(screen.getByRole("img").getAttribute("aria-label")).toBe(
    "Price and signals, 100000 bars, 0 entry signals, 0 exit signals, 0 receipt markers, 100000 simulated fills",
  );
  // Closes span 100 to 103, so the ticks step by 1.5.
  expect([...document.querySelectorAll(".kbot-research__price-trades-tick")].map(tick => tick.textContent))
    .toEqual(["103.0", "101.5", "100.0"]);
});
