import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { TimedEquity as Series, TimedEquityMonth, TimedEquityRow } from "./client";
import type { VisibleRange } from "./PriceWithTradesChart";
import { TimedEquity } from "./TimedEquity";

/**
 * What the per-bar charts draw (ADR 0808): axes labelled with their
 * gridlines' exact values, lines thinned to what the pixels need without
 * losing a peak or trough, the drawdown with 0 at the top, null drawdowns
 * left out, month tints that follow the sign, and why a month has no
 * return. Series are synthetic backtest marks, never market performance.
 * Without layout the charts are drawn 640 units wide.
 */

afterEach(cleanup);

const HOUR = 3_600_000;
const T0 = 1706745600000; // 2024-02-01 00:00 UTC

const ZOOM: TimedEquityRow[] = [
  [T0 - 3 * HOUR, "10000.00", "10000", "0"],
  [T0 - 2 * HOUR, "10250.5", "9900", "0"],
  [T0 - HOUR, "10100", "9950", "1.468221062387200624359787327"],
  [T0, "8200", "10200", "20.00390224867079654650992635"],
  [T0 + HOUR, "9000", "10100", "12.19940490707770352665723623"],
];

const ONE_MONTH: TimedEquityMonth[] = [{ month: "2024-02", partial: true, gap: false, return_pct: "1.00" }];

function series(rows: TimedEquityRow[], months: TimedEquityMonth[]): Series {
  return {
    job_id: "job-a",
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    series_sha256: "c3".repeat(32),
    rows,
    months,
  };
}

async function show(rows: TimedEquityRow[], range: VisibleRange | null = null, months = ONE_MONTH): Promise<HTMLElement> {
  const trace = rows.map(([bar_ts]) => ({ bar_ts }));
  const read = vi.fn(async () => ({ status: "loaded" as const, equity: series(rows, months) }));
  render(<TimedEquity jobId="job-a" trace={trace} read={read} range={range} canZoom={range !== null} />);
  fireEvent.click(screen.getByRole("button", { name: "Show per-bar equity" }));
  await screen.findByTestId("research-timed-equity-readout");
  return screen.getByTestId("research-timed-equity");
}

function plotOf(svg: HTMLElement): { left: number; top: number; width: number; height: number } {
  const plot = svg.querySelector(".kbot-research__equity-curve-plot")!;
  return {
    left: Number(plot.getAttribute("x")),
    top: Number(plot.getAttribute("y")),
    width: Number(plot.getAttribute("width")),
    height: Number(plot.getAttribute("height")),
  };
}

function pointsOf(testId: string): Array<[string, number]> {
  return screen
    .getByTestId(testId)
    .getAttribute("points")!
    .trim()
    .split(" ")
    .map((pair) => {
      const [x, y] = pair.split(",");
      return [x, Number(y)];
    });
}

/**
 * Each tick's label read as a number sits where that number belongs on a
 * straight axis whose top and bottom gridlines are the plot's edges.
 */
function expectLabelsAreTheirGridlines(testId: string, zeroAtTop: boolean): string[] {
  const svg = screen.getByTestId(testId);
  const plot = plotOf(svg);
  const ticks = [...svg.querySelectorAll("g")]
    .filter((group) => group.querySelector(".kbot-research__equity-curve-tick") !== null)
    .map((group) => ({
      y: Number(group.querySelector("line")!.getAttribute("y1")),
      label: group.querySelector("text")!.textContent!,
    }));
  const labels = ticks.map((tick) => tick.label);
  expect(new Set(labels).size).toBe(labels.length);
  expect(labels.length).toBeGreaterThanOrEqual(2);
  const values = labels.map((label) => Number(label.replace(/%$/, "")));
  const high = Math.max(...values);
  const low = Math.min(...values);
  ticks.forEach((tick, index) => {
    const share = zeroAtTop ? (values[index] - low) / (high - low) : (high - values[index]) / (high - low);
    expect(tick.y).toBeCloseTo(plot.top + share * plot.height, 6);
  });
  return labels;
}

describe("Per-bar charts", () => {
  it("labels every gridline with exactly its value, on both axes", async () => {
    await show(ZOOM);
    expectLabelsAreTheirGridlines("research-timed-equity-values", false);
    expect(expectLabelsAreTheirGridlines("research-timed-equity-losses", true)[0]).toBe("0%");
  });

  it("labels the drawdown axis exactly when the window has no drawdown", async () => {
    await show(ZOOM, { startIndex: 0, endIndex: 1 });
    expect(expectLabelsAreTheirGridlines("research-timed-equity-losses", true)).toEqual([
      "0.00%",
      "0.25%",
      "0.50%",
      "0.75%",
      "1.00%",
    ]);
  });

  it("labels a nearly flat equity axis exactly", async () => {
    const flat: TimedEquityRow[] = [
      [T0, "10000.00", "10000", "0"],
      [T0 + HOUR, "10000.01", "10000", "0"],
      [T0 + 2 * HOUR, "10000.00", "10000", "0.0000999999"],
    ];
    await show(flat);
    const labels = expectLabelsAreTheirGridlines("research-timed-equity-values", false);
    expect(labels).toContain("10000.0100");
    expect(labels).toContain("10000.0000");
  });

  it("thins a long line to the plot's pixels yet keeps each column's first, lowest, highest and last bar", async () => {
    const count = 20_000;
    const rows: TimedEquityRow[] = Array.from({ length: count }, (_, index) => [
      T0 + index * HOUR,
      index === 7777 ? "150" : index === 12_345 ? "50" : "100",
      "100",
      "0",
    ]);
    await show(rows);
    const plot = plotOf(screen.getByTestId("research-timed-equity-values"));
    const points = pointsOf("research-timed-equity-strategy");
    expect(points.length).toBeLessThanOrEqual(4 * plot.width);
    const xAt = (index: number): string => (plot.left + (index / (count - 1)) * plot.width).toFixed(2);
    const xs = points.map(([x]) => x);
    for (const index of [0, 7777, 12_345, count - 1]) {
      expect(xs).toContain(xAt(index));
    }
    const ys = points.map(([, y]) => y);
    expect(points.find(([x]) => x === xAt(7777))![1]).toBe(Math.min(...ys));
    expect(points.find(([x]) => x === xAt(12_345))![1]).toBe(Math.max(...ys));
  });

  it("draws the drawdown down from 0 at the top", async () => {
    await show(ZOOM);
    const plot = plotOf(screen.getByTestId("research-timed-equity-losses"));
    const ys = pointsOf("research-timed-equity-drawdown").map(([, y]) => y);
    expect(ys).toHaveLength(5);
    expect(ys[0]).toBeCloseTo(plot.top, 6);
    expect(ys[1]).toBeCloseTo(plot.top, 6);
    // Deeper loss, lower line: the order of the served drawdowns.
    expect([...ys].sort((a, b) => a - b)).toEqual([ys[0], ys[1], ys[2], ys[4], ys[3]]);
  });

  it("leaves out drawdowns that are null at the start, and draws none when all are", async () => {
    const early: TimedEquityRow[] = [
      [T0, "0", "100", null],
      [T0 + HOUR, "-5", "100", null],
      [T0 + 2 * HOUR, "10", "100", "0"],
      [T0 + 3 * HOUR, "8", "100", "20.0"],
      [T0 + 4 * HOUR, "9", "100", "10.0"],
    ];
    const section = await show(early, { startIndex: 0, endIndex: 4 });
    const plot = plotOf(screen.getByTestId("research-timed-equity-losses"));
    const points = pointsOf("research-timed-equity-drawdown");
    expect(points).toHaveLength(3);
    expect(points[0][0]).toBe((plot.left + (2 / 4) * plot.width).toFixed(2));
    fireEvent.change(within(section).getByRole("slider", { name: "Inspect bar" }), { target: { value: "0" } });
    expect(screen.getByTestId("research-timed-equity-readout-drawdown").textContent).toBe(
      "none while equity has not been above 0",
    );
    cleanup();

    const never: TimedEquityRow[] = early.map(([ts, equity, held]) => [ts, equity === "10" ? "0" : "-1", held, null]);
    await show(never);
    expect(screen.queryByTestId("research-timed-equity-losses")).toBeNull();
    expect(screen.getByTestId("research-timed-equity-no-drawdown").textContent).toBe(
      "No drawdown in these bars: equity has not been above 0.",
    );
  });

  it("tints a gain and a loss in their own colours, and a zero or missing return not at all", async () => {
    const months: TimedEquityMonth[] = [
      { month: "2024-01", partial: true, gap: false, return_pct: "4.5" },
      { month: "2024-02", partial: false, gap: false, return_pct: "-4.5" },
      { month: "2024-03", partial: false, gap: false, return_pct: "0.00" },
      { month: "2024-04", partial: true, gap: true, return_pct: null },
    ];
    await show(ZOOM, null, months);
    const heatmap = screen.getByTestId("research-timed-equity-heatmap");
    const style = (month: string): string => heatmap.querySelector(`[data-month="${month}"]`)!.getAttribute("style") ?? "";
    expect(style("2024-01")).toContain("var(--seafoam)");
    expect(style("2024-01")).not.toContain("var(--coral)");
    expect(style("2024-02")).toContain("var(--coral)");
    expect(style("2024-02")).not.toContain("var(--seafoam)");
    expect(style("2024-03")).toBe("");
    expect(style("2024-04")).toBe("");
  });

  it("says a month has no return because its equity started at or below 0", async () => {
    const months: TimedEquityMonth[] = [{ month: "2024-02", partial: true, gap: false, return_pct: null }];
    await show(ZOOM, null, months);
    const tile = screen.getByTestId("research-timed-equity-heatmap").querySelector('[data-month="2024-02"]')!;
    expect(tile.textContent).toBe("FebNo returnPart of the month · Started at or below 0");
    expect(screen.getByTestId("research-timed-equity-month-2024-02").textContent).toBe(
      "2024-02no return: started at or below 0yesno",
    );
  });
});
