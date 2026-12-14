import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { PriceWithTradesChart, readPriceSeries, type TradeMarker } from "./PriceWithTradesChart";

afterEach(cleanup);

it("batches hollow and filled diamonds separately at dense resolutions", () => {
  const series = Array.from({ length: 2400 }, (_, index) => ({ index, barTs: index + 100, close: 10 }));
  const markers: TradeMarker[] = series.flatMap((point): TradeMarker[] => {
    const receipt: TradeMarker = { ...point, source: "receipt.trades", side: "buy" };
    return point.index % 2 ? [receipt] : [{ ...receipt, source: "trace.target" }, receipt];
  });
  render(<PriceWithTradesChart series={series} markers={markers} />);
  const paths = screen.getAllByTestId("research-price-trade-marker-buy");
  expect(paths.length).toBeLessThan(500);
  const diamonds = paths.filter(path => path.textContent?.includes("receipt"));
  expect(diamonds.length).toBeGreaterThan(0);
  const seen: number[] = [];
  for (const path of diamonds) {
    const stamps = path.getAttribute("data-bar-ts")!.split(" ").map(Number);
    const shared = path.getAttribute("data-shared") === "true";
    expect(stamps.every(stamp => (stamp % 2 === 0) === shared)).toBe(true);
    expect(path.getAttribute("d")!.split(" Z").length - 1).toBe(stamps.length);
    seen.push(...stamps);
  }
  expect(seen.sort((a, b) => a - b)).toEqual(series.map(point => point.barTs));
});

it("zooms inclusive bar indices, selects original signals and resets the chart", () => {
  const series = Array.from({ length: 20 }, (_, index) => ({ index, barTs: 1000 + index, close: 10 + index }));
  const markers: TradeMarker[] = [2, 11].map(i => ({ ...series[i], side: "buy", source: "trace.target" }));
  const onSelectBar = vi.fn();
  render(<PriceWithTradesChart series={series} markers={markers} onSelectBar={onSelectBar} />);
  fireEvent.change(screen.getByLabelText("Start bar"), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText("End bar"), { target: { value: "12" } });
  const points = screen.getByTestId("research-price-with-trades-line").getAttribute("points")!.split(" ");
  expect(points).toHaveLength(3);
  expect(points[0]).toMatch(/^52\.00,/);
  expect(points[2]).toMatch(/^628\.00,/);
  const signal = screen.getByTestId("research-price-trade-marker-buy");
  fireEvent.keyDown(signal, { key: "Enter" });
  expect(onSelectBar).toHaveBeenLastCalledWith(1011, 11);
  fireEvent.click(signal);
  expect(onSelectBar).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
  expect(screen.getAllByTestId("research-price-trade-marker-buy")).toHaveLength(2);
});

it("opens an offscreen input, echoes the range and plots actual fills only on demand", async () => {
  const getFills = vi.fn().mockResolvedValue({ fills: {
    "1901": [
      { side: "buy", price: "100.05", qty: "4", fee: "1", is_stop: false },
      { side: "sell", price: "77.77", qty: "4", fee: "1", is_stop: true },
    ],
  } });
  const client: ResearchClient = {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(), getFills,
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 1000 }, (_, index) => ({
        bar_ts: 1000 + index, input: { close: 100 }, target: { reason: index === 900 ? "entry" : "flat" },
        conditions: [],
      })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "zoom" }} />);
  const trace = await screen.findByTestId("research-trace-scroll");
  fireEvent.change(screen.getByLabelText("Start bar"), { target: { value: "899" } });
  expect(screen.getByTestId("research-result-context").textContent).toContain("899–999");
  expect(getFills).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("research-price-trade-marker-buy"));
  expect(trace.scrollTop).toBeGreaterThan(0);
  expect(within(trace).getByRole("button", { name: "1900" })).toBeDefined();
  const stop = await screen.findByTestId("research-price-fill-stop");
  expect(stop.textContent).toContain("77.77");
  expect(screen.getByTestId("research-price-fill-buy").textContent).toContain("100.05");
  fireEvent.keyDown(stop, { key: "Enter" });
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("77.77");
  fireEvent.change(screen.getByLabelText("End bar"), { target: { value: "900" } });
  expect(screen.queryByTestId("research-price-fill-stop")).toBeNull();
  expect(getFills).toHaveBeenCalledTimes(1);
});

it("never treats the fallback x index as an execution timestamp", () => {
  const fills = { "1": [{ side: "buy" as const, price: "10", qty: "1", fee: "0", is_stop: false }] };
  const series = readPriceSeries([{ input: { close: 10 } }, { input: { close: 11 } }]);
  render(<PriceWithTradesChart series={series} markers={[]} fills={fills} />);
  expect(screen.queryByTestId("research-price-fill-buy")).toBeNull();
});

it("keeps an undated decision separate from the same numeric timestamp", async () => {
  const client: ResearchClient = {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: [
        { bar_ts: 1, input: { close: 40 }, target: { reason: "entry" } },
        { input: { close: 77 }, target: { reason: "entry" } },
      ],
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "mixed" }} />);
  const markers = await screen.findAllByTestId("research-price-trade-marker-buy");
  expect(markers.length).toBe(2);
  fireEvent.click(markers[1]);
  expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: 77");
  const scroll = screen.getByTestId("research-trace-scroll");
  expect(within(scroll).getAllByRole("button", { pressed: true })).toHaveLength(1);
});

it("keeps a trace selection stable when delayed fill markers arrive, until the overlay is requested", async () => {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const getFills = vi.fn(async () => {
    await pending;
    return { fills: { "3000": [
      { side: "buy" as const, price: "100.05", qty: "1", fee: "0", is_stop: false },
    ] } };
  });
  const client: ResearchClient = {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(), getFills,
    getResult: async () => ({
      legacy_receipt: {},
      trace: [1000, 2000, 3000].map(bar_ts => ({
        bar_ts, input: { close: 100 }, target: { reason: bar_ts === 2000 ? "entry" : "flat" }, conditions: [],
      })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "delayed" }} />);
  const trace = await screen.findByTestId("research-trace-scroll");
  fireEvent.click(within(trace).getByRole("button", { name: "1000" }));
  const before = screen.getByTestId("research-result").textContent;
  expect(getFills).toHaveBeenCalledTimes(1);
  await act(async () => { release(); await pending; });
  expect(screen.getByTestId("research-result").textContent).toBe(before);
  fireEvent.click(screen.getByRole("button", { name: "Show fill markers" }));
  expect(screen.getByTestId("research-price-fill-buy").textContent).toContain("100.05");
  expect(getFills).toHaveBeenCalledTimes(1);
});
