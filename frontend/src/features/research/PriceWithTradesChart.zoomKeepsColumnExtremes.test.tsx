import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { EquityCurveChart } from "./EquityCurveChart";
import { PriceWithTradesChart, type TradeMarker } from "./PriceWithTradesChart";

afterEach(cleanup);

// The charts' 640 by 200 frame: a 576-unit plot from x 52 and y 16, 156 units tall.
const PLOT = 576;
const BARS = 100_000;
// A spike before the zoom window and a trough inside it; jitter keeps most
// column extremes away from the column's first and last bar.
const closes = Array.from({ length: BARS }, (_, i) =>
  i === 10_000 ? 500 : i === 45_000 ? 1 : 100 + 10 * Math.sin(i / 97) + ((i * 7919) % 101) / 100);
const series = closes.map((close, index) => ({ index, barTs: 1_000_000 + index, close }));
const markers: TradeMarker[] = series
  .filter(point => point.index % 41 === 3)
  .map((point, n) => ({ ...point, side: n % 2 ? "sell" : "buy", source: "trace.target" }));

/**
 * What the line must hold for bars start..end of the original closes, worked
 * out apart from the renderer: every close while each plot unit has at most
 * four, otherwise each unit's first, lowest, highest and last close, in time
 * order, on a scale from that window's own closes.
 */
function expectedLine(values: number[], start: number, end: number): string[] {
  const count = end - start + 1;
  let low = Infinity;
  let high = -Infinity;
  for (let i = start; i <= end; i++) {
    low = Math.min(low, values[i]);
    high = Math.max(high, values[i]);
  }
  let kept = Array.from({ length: count }, (_, offset) => offset);
  if (count > PLOT * 4) {
    const columns = new Map<number, number[]>();
    kept.forEach(offset => {
      const column = Math.min(PLOT - 1, Math.floor((offset * PLOT) / (count - 1)));
      const members = columns.get(column) ?? [];
      members.push(offset);
      columns.set(column, members);
    });
    const chosen = new Set<number>();
    for (const members of columns.values()) {
      let lowest = members[0];
      let highest = members[0];
      for (const offset of members) {
        if (values[start + offset] < values[start + lowest]) lowest = offset;
        if (values[start + offset] > values[start + highest]) highest = offset;
      }
      for (const offset of [members[0], lowest, highest, members[members.length - 1]]) chosen.add(offset);
    }
    kept = [...chosen].sort((a, b) => a - b);
  }
  return kept.map(offset => [
    (52 + (offset / (count - 1)) * PLOT).toFixed(2),
    (16 + ((high - values[start + offset]) / (high - low)) * 156).toFixed(2),
  ].join(","));
}

const line = (testId: string) => screen.getByTestId(testId).getAttribute("points")!.split(" ");

function markerBars(): number[] {
  return [...screen.getByTestId("research-price-with-trades-svg").querySelectorAll("path[data-bar-ts]")]
    .flatMap(path => path.getAttribute("data-bar-ts")!.split(" ").map(Number))
    .sort((a, b) => a - b);
}

const barsBetween = (start: number, end: number) =>
  markers.filter(marker => marker.index >= start && marker.index <= end).map(marker => marker.barTs);

function zoom(start: number, end: number): void {
  fireEvent.change(screen.getByRole("slider", { name: "End bar" }), { target: { value: String(end) } });
  fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: String(start) } });
  expect(screen.getByText(`Bars ${start}–${end}`)).toBeDefined();
}

it("keeps every plot column's first, lowest, highest and last close of 100,000 bars, and rebuilds them from the original closes on zoom", () => {
  render(<PriceWithTradesChart series={series} markers={markers} />);
  const full = line("research-price-with-trades-line");
  expect(full.length).toBeLessThanOrEqual(PLOT * 4);
  expect(full).toEqual(expectedLine(closes, 0, BARS - 1));
  expect(markerBars()).toEqual(barsBetween(0, BARS - 1));

  // Still dense: each column comes from the window's own closes, scaled to the
  // window, so the spike at bar 10,000 no longer sets the top of the plot.
  zoom(20_000, 59_999);
  expect(line("research-price-with-trades-line")).toEqual(expectedLine(closes, 20_000, 59_999));
  expect(barsBetween(20_000, 59_999).length).toBeGreaterThan(640);
  expect(markerBars()).toEqual(barsBetween(20_000, 59_999));

  // At most four bars per plot unit: every close in the window, none invented.
  zoom(57_000, 59_000);
  expect(line("research-price-with-trades-line")).toEqual(expectedLine(closes, 57_000, 59_000));
  expect(line("research-price-with-trades-line")).toHaveLength(2_001);
  expect(markerBars()).toEqual(barsBetween(57_000, 59_000));

  zoom(58_017, 58_019);
  expect(line("research-price-with-trades-line")).toEqual(expectedLine(closes, 58_017, 58_019));
  expect(markerBars()).toEqual([1_058_018]);

  fireEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
  expect(line("research-price-with-trades-line")).toEqual(full);
  expect(markerBars()).toEqual(barsBetween(0, BARS - 1));
});

it("keeps every plot column's first, lowest, highest and last value of a 100,000-sample equity line", () => {
  render(<EquityCurveChart series={closes} />);
  expect(line("research-equity-curve-line")).toEqual(expectedLine(closes, 0, BARS - 1));
});
