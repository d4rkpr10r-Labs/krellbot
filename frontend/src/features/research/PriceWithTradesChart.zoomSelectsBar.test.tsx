import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { PriceWithTradesChart, type TradeMarker } from "./PriceWithTradesChart";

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
