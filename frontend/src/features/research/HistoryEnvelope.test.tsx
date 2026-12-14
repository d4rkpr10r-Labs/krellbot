import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { PriceWithTradesChart } from "./PriceWithTradesChart";
import { EquityCurveChart } from "./EquityCurveChart";
import { envelopeIndices } from "./historyEnvelope";

afterEach(cleanup);

it("retains first, low, high and last in chronological order even when the high precedes the low", () => {
  const data = [11, 44, 10, 10, 7, 13, 14, 3, 4, 18, 16, 15];
  expect(envelopeIndices(data.length, 2, i => data[i])).toEqual([0, 1, 4, 5, 6, 7, 9, 11]);
  expect(envelopeIndices(0, 8, () => 0)).toEqual([]);
  expect(envelopeIndices(1, 8, () => 0)).toEqual([0]);
});

it("keeps the actual extreme indices and every sparse sample", () => {
  const values = Array.from({ length: 100_000 }, (_, i) => 100 + Math.sin(i) * Math.cos(i / 100));
  const indices = envelopeIndices(values.length, 576, i => values[i]);
  expect(indices.length).toBeLessThanOrEqual(4 * 576);
  expect(indices[0]).toBe(0);
  expect(indices.at(-1)).toBe(99_999);
  expect(indices.every((value, index) => !index || indices[index - 1] < value)).toBe(true);
  const columns = new Map<number, number[]>();
  values.forEach((_, i) => {
    const key = Math.min(575, Math.floor(576 * i / 99_999));
    const bucket = columns.get(key) ?? [];
    bucket.push(i);
    columns.set(key, bucket);
  });
  const selected = new Set(indices);
  for (const bucket of columns.values()) {
    const ranked = [...bucket].sort((a, b) => values[a] - values[b]);
    expect([bucket[0], bucket.at(-1)!, ranked[0], ranked.at(-1)!].every(i => selected.has(i))).toBe(true);
  }
  expect(envelopeIndices(32, 576, i => values[i])).toEqual(values.slice(0, 32).map((_, i) => i));
});

function points(testId: string) {
  return screen.getByTestId(testId).getAttribute("points")!.trim().split(" ");
}

it("recomputes from original data on zoom and reset without changing the marker's index", () => {
  const series = Array.from({ length: 100_000 }, (_, index) => ({
    index, barTs: 1000 + index, close: index === 50_001 ? 27 : 10,
  }));
  const markers = [{ ...series[50_001], source: "trace.target" as const, side: "buy" as const }];
  const chart = (visibleRange: {startIndex: number; endIndex: number} | null) =>
    <PriceWithTradesChart series={series} markers={markers} visibleRange={visibleRange} />;
  const view = render(chart(null));
  const line = "research-price-with-trades-line";
  const original = points(line);
  expect(original.length).toBeLessThanOrEqual(4 * 576);
  expect(original.some(p => p.endsWith(",16.00"))).toBe(true);
  view.rerender(chart({ startIndex: 50_000, endIndex: 50_002 }));
  expect(points(line)).toEqual(["52.00,172.00", "340.00,16.00", "628.00,172.00"]);
  expect(screen.getByTestId("research-price-trade-marker-buy").getAttribute("data-bar-ts")).toBe("51001");
  view.rerender(chart(null));
  expect(points(line)).toEqual(original);
  view.rerender(<EquityCurveChart series={series.map(row => row.close)} />);
  expect(points("research-equity-curve-line").length).toBeLessThanOrEqual(4 * 640);
});
