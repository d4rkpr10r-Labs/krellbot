import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { EquityCurveChart } from "./EquityCurveChart";
import * as prices from "./PriceWithTradesChart";
import type { FillLeg } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("selecting a different trace row preserves the price chart until the result changes", async () => {
  const markerRead = vi.spyOn(prices, "readTradeMarkers");
  const serialize = vi.spyOn(JSON, "stringify");
  const storedCalls = () => serialize.mock.calls.filter(([value]) =>
    value && typeof value === "object" && "legacy_receipt" in value && "trace" in value).length;
  let revision = 1;
  const client: ResearchClient = {
    submitRun: async () => ({ id: "simulated", state: "queued" }),
    cancelJob: async () => undefined,
    getJob: async () => ({ id: "simulated", state: "succeeded" }),
    getResultDownload: async () => new Response("{}"),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 1000 }, (_, index) => ({
        bar_ts: revision * 10000 + index,
        input: { close: 10 + index },
        conditions: [],
      })),
    }),
  };
  render(<ResearchView client={client} />);
  for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "100000"]] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  const trace = await screen.findByTestId("research-trace-scroll");
  const before = markerRead.mock.calls.length;
  const rawBefore = storedCalls();
  expect(rawBefore).toBeGreaterThan(0);
  expect(before).toBeGreaterThan(0);
  for (const index of [0, 2]) {
    fireEvent.click(within(trace).getByRole("button", { name: String(10000 + index) }));
    expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: " + (10 + index));
    expect(markerRead).toHaveBeenCalledTimes(before);
    expect(storedCalls()).toBe(rawBefore);
  }
  revision++;
  fireEvent.click(screen.getByRole("button", { name: /load result/i }));
  await screen.findByRole("button", { name: "20000" });
  expect(markerRead.mock.calls.length).toBeGreaterThan(before);
  expect(storedCalls()).toBeGreaterThan(rawBefore);
});

it("keeps every dense signal path and timestamp while bounding SVG nodes", () => {
  const series = Array.from({ length: 2_400 }, (_, index) => ({
    index, barTs: 10000 + index, close: index % 2 ? 20 : 10,
  }));
  const markers: prices.TradeMarker[] = series.map(point => ({
    ...point, side: point.index % 2 ? "sell" : "buy", source: "trace.target",
  }));
  render(<prices.PriceWithTradesChart series={series} markers={markers} />);
  const svg = screen.getByTestId("research-price-with-trades-svg");
  const paths = Array.from(svg.querySelectorAll("path[data-side]"));
  expect(paths.length).toBeLessThan(400);
  expect(paths.every(path => path.getAttribute("shape-rendering") === "crispEdges")).toBe(true);
  expect(paths.every(path => path.getAttribute("data-dense") === "true")).toBe(true);
  for (const side of ["buy", "sell"]) {
    const group = paths.filter(path => path.getAttribute("data-side") === side);
    const bars = group.flatMap(path => path.getAttribute("data-bar-ts")!.split(" ").map(Number));
    expect(bars).toEqual(markers.filter(marker => marker.side === side).map(marker => marker.barTs));
    const origins = group.flatMap(path => Array.from(path.getAttribute("d")!.matchAll(/M ([\d.]+) ([\d.]+)/g),
      ([, x, y]) => [x, y]));
    expect(origins).toEqual(bars.map(bar => [
      (52 + 576 * (bar - 10000) / (series.length - 1)).toFixed(2),
      side === "buy" ? "166.00" : "22.00",
    ]));
  }
});

it("keeps hollow and solid receipt diamonds in separate dense paths at their own bars", () => {
  const n = 1_200;
  const series = Array.from({ length: n }, (_, index) => ({
    index, barTs: 10000 + index, close: index % 2 ? 20 : 10,
  }));
  const signals: prices.TradeMarker[] = series.filter(point => point.index % 3 !== 2).map(point => ({
    ...point, side: point.index % 2 ? "sell" : "buy", source: "trace.target",
  }));
  // Receipts at 6k share a signal bar; receipts at 6k + 5 do not, and they
  // often fall in the same plot column with the same side.
  const receipts: prices.TradeMarker[] = series
    .filter(point => point.index % 6 === 0 || point.index % 6 === 5)
    .map(point => ({ ...point, side: Math.floor(point.index / 6) % 2 ? "sell" : "buy", source: "receipt.trades" }));
  render(<prices.PriceWithTradesChart series={series} markers={[...signals, ...receipts]} />);
  const paths = [...screen.getByTestId("research-price-with-trades-svg").querySelectorAll("path[data-side]")];
  expect(paths.length).toBeLessThan(signals.length + receipts.length);
  expect(paths.every(path => path.getAttribute("data-dense") === "true")).toBe(true);
  const isReceipt = (path: Element) => path.querySelector("title")!.textContent!.includes("receipt");
  const barsOf = (group: Element[]) => group.flatMap(path => path.getAttribute("data-bar-ts")!.split(" ").map(Number));
  const signalPaths = paths.filter(path => !isReceipt(path));
  expect(signalPaths.every(path => !path.hasAttribute("data-shared"))).toBe(true);
  expect(barsOf(signalPaths).sort()).toEqual(signals.map(marker => marker.barTs).sort());
  const signalBars = new Set(signals.map(marker => marker.barTs));
  const xAt = (index: number) => 52 + (index / (n - 1)) * 576;
  const yAt = (close: number) => 16 + ((20 - close) / 10) * 156;
  for (const side of ["buy", "sell"]) {
    for (const shared of [true, false]) {
      const group = paths.filter(path => isReceipt(path) && path.getAttribute("data-side") === side
        && (path.getAttribute("data-shared") === "true") === shared);
      const expected = receipts.filter(marker => marker.side === side && signalBars.has(marker.barTs) === shared);
      expect(expected.length).toBeGreaterThan(0);
      expect(barsOf(group)).toEqual(expected.map(marker => marker.barTs));
      expect(group.map(path => path.getAttribute("d")).join(" ")).toBe(expected.map(marker => shared
        ? `M ${xAt(marker.index)} ${yAt(marker.close) - 11} l 10 11 -10 11 -10 -11 Z`
        : `M ${xAt(marker.index)} ${yAt(marker.close) - 6} l 5 6 -5 6 -5 -6 Z`).join(" "));
    }
  }
});


it("bounds dense chart lines to exact column extrema and endpoints", () => {
  const series = Array.from({ length: 100_000 }, (_, index) => ({
    barTs: 10000 + index, index, close: index === 90_001 ? 6 : 10,
  }));
  render(<>
    <prices.PriceWithTradesChart series={series} markers={[]} />
    <EquityCurveChart series={series.map(r => r.close)} />
  </>);
  for (const id of ["research-price-with-trades-line", "research-equity-curve-line"]) {
    const points = screen.getByTestId(id).getAttribute("points")!.split(" ");
    expect(points.length).toBeLessThanOrEqual(640 * 4);
    expect(new Set(points.map(p => p.split(",")[1])).size).toBe(2);
  }
});

it("keeps each dense column's first, low, high and last point in time order, ending on the final close", () => {
  // 576 plot columns of five points each; the last column also holds the final close.
  const columns = 576;
  const values = Array.from({ length: columns * 5 + 1 }, (_, index) => {
    const column = Math.min(columns - 1, Math.floor(index / 5));
    const highFirst = column % 2 === 0;
    return [10, highFirst ? 14 : 7, 11, highFirst ? 7 : 14, 12, 9][index - column * 5];
  });
  const kept = Array.from({ length: columns }, (_, column) => {
    const first = column * 5;
    return [first, first + 1, first + 3, column === columns - 1 ? values.length - 1 : first + 4];
  }).flat();
  const expected = kept.map(index => [
    (52 + (index / (values.length - 1)) * 576).toFixed(2),
    (16 + ((14 - values[index]) / 7) * 156).toFixed(2),
  ].join(",")).join(" ");
  render(<>
    <prices.PriceWithTradesChart series={values.map((close, index) => ({ barTs: 10000 + index, index, close }))} markers={[]} />
    <EquityCurveChart series={values} />
  </>);
  for (const id of ["research-price-with-trades-line", "research-equity-curve-line"]) {
    expect(screen.getByTestId(id).getAttribute("points")).toBe(expected);
  }
});

it("navigates past fills without rescanning early trace timestamps or fill legs", async () => {
  const barRead = vi.fn(() => 10000);
  const legRead = vi.fn(() => "buy" as const);
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({length: 2000}, (_, index) => ({
        get bar_ts() { return index === 0 ? barRead() : 10000 + index; },
        input: { close: 10 + index }, conditions: [],
        target: index === 0 ? {reason:"entry", long:true, stop_price:9} : {reason:"flat"},
      })),
    }),
    getFills: async () => ({fills: {
      "10001": [{get side() { return legRead(); }, qty:"1", price:"11", fee:"0", is_stop:false}],
      "10008": [{side:"sell", qty:"1", price:"18", fee:"0", is_stop:false}],
    }}),
  };
  render(<ResearchView client={client} openedJob={{id: "ordered"}} />);
  const list = await screen.findByTestId("research-trace-scroll");
  const select = (index:number) => fireEvent.click(within(list).getByRole("button", {name:String(10000 + index)}));
  select(4);
  await screen.findByText(/resting since the buy on bar 10001/i);
  legRead.mockClear();
  barRead.mockClear();
  select(9);
  expect(screen.getByTestId("research-bar-stop").textContent).toContain("no open position");
  select(6);
  expect(screen.getByTestId("research-bar-stop").textContent).toContain("resting since the buy on bar 10001");
  expect(legRead).not.toHaveBeenCalled();
  expect(barRead).not.toHaveBeenCalled();
});

function storedClient(trace: Array<Record<string, unknown>>, fills?: Record<string, FillLeg[]>): ResearchClient {
  return {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({ legacy_receipt: {}, trace }),
    ...(fills ? { getFills: async () => ({ fills }) } : {}),
  };
}

it("selects the first row with a label when stored timestamps are unordered or not numbers", async () => {
  const bar = (bar_ts: unknown, close: number) => ({ bar_ts, input: { close }, conditions: [] });
  const cases: Array<[Array<Record<string, unknown>>, Array<[string, number, number]>]> = [
    // A null timestamp is labelled by its row index.
    [[bar(null, 11), bar(20000, 22), bar(30000, 33)], [["0", 0, 11], ["30000", 0, 33]]],
    [[bar(30000, 33), bar(10000, 11), bar(20000, 22)], [["30000", 0, 33], ["10000", 0, 11]]],
    // Either row with a repeated timestamp opens the first of them.
    [[bar(10000, 11), bar(10000, 99), bar(30000, 33)], [["10000", 1, 11], ["30000", 0, 33]]],
  ];
  for (const [trace, picks] of cases) {
    render(<ResearchView client={storedClient(trace)} openedJob={{ id: "stored" }} />);
    const list = await screen.findByTestId("research-trace-scroll");
    for (const [label, nth, close] of picks) {
      fireEvent.click(within(list).getAllByRole("button", { name: label })[nth]);
      expect(screen.getByTestId("research-bar-detail").textContent).toContain(`close: ${close}`);
    }
    cleanup();
  }
});

it("replays fills in time order when their keys arrive out of order and cross a digit boundary", async () => {
  // Keys past 2^32 keep arrival order, and text order puts 10000000001000 first.
  const at = (index: number) => 9_999_999_996_000 + index * 1000;
  const trace = Array.from({ length: 8 }, (_, index) => ({
    bar_ts: at(index), input: { close: 10 + index }, conditions: [],
    target: index === 0 ? { reason: "entry", long: true, stop_price: 9 } : { reason: index === 4 ? "exit" : "flat" },
  }));
  const fills: Record<string, FillLeg[]> = {
    [String(at(5))]: [{ side: "sell", qty: "1", price: "15", fee: "0", is_stop: false }],
    [String(at(1))]: [{ side: "buy", qty: "1", price: "11", fee: "0", is_stop: false }],
  };
  render(<ResearchView client={storedClient(trace, fills)} openedJob={{ id: "unsorted" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  const select = (index: number) => fireEvent.click(within(list).getByRole("button", { name: String(at(index)) }));
  select(3);
  await screen.findByText(new RegExp(`resting since the buy on bar ${at(1)}`));
  select(6);
  expect(screen.getByTestId("research-bar-stop").textContent).toContain("none (no open position)");
});

it("reuses validated closing prices for marker placement without decoding every bar again", () => {
  const read = vi.fn(() => "12.23");
  const trace = [{bar_ts: 17000, input:{get close() { return read(); }}, target:{reason:"entry"}}];
  const series = prices.readPriceSeries(trace);
  const markers = prices.readTradeMarkers({}, trace, series);
  expect(read).toHaveBeenCalledTimes(1);
  expect(markers).toEqual([{barTs:17000,index:0,close:12.23,side:"buy",source:"trace.target"}]);
});

it("encodes exact triangle offsets once for every dense marker", () => {
  const series = Array.from({length: 1000}, (_, i) => ({barTs: i+1, index:i, close:i%2 ? 8 : 10}));
  const markers: prices.TradeMarker[] = series.map(p => ({
    ...p,side:p.index%2 ? "buy":"sell",source:"trace.target",
  }));
  render(<prices.PriceWithTradesChart series={series} markers={markers} />);
  const paths = [...screen.getByTestId("research-price-with-trades-svg").querySelectorAll("path[data-side]")];
  for (const side of ["buy", "sell"]) {
    const d = paths.filter(p=>p.getAttribute("data-side") === side).map(p=>p.getAttribute("d")).join(" ");
    expect(d.match(side === "buy" ? /l5 10h-10Z/g : /l5 -10h-10Z/g)).toHaveLength(500);
  }
});
