import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import * as prices from "./PriceWithTradesChart";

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
