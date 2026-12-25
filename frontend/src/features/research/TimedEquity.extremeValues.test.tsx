import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { TimedEquityMonth, TimedEquityRow } from "./client";
import { niceScale, TimedEquity, type Scale } from "./TimedEquity";

/**
 * The per-bar charts at the edges of what a backtest can serve (ADR 0808):
 * amounts of up to 64 digits, tiny and negative equity, flat and nearly
 * flat windows, and figures too large for a float. Every axis stops, never
 * draws NaN, and labels each gridline with its own value or not at all.
 * The figures are synthetic, never market performance.
 */

afterEach(cleanup);

/** Half of a - b, which stays finite where a - b would overflow. */
const halfGap = (a: number, b: number): number => a / 2 - b / 2;

function expectSound(scale: Scale, low: number, high: number): void {
  expect(Number.isFinite(scale.min)).toBe(true);
  expect(Number.isFinite(scale.max)).toBe(true);
  expect(scale.max).toBeGreaterThan(scale.min);
  expect(scale.labels).toHaveLength(scale.ticks.length);
  expect(scale.ticks.length).toBeLessThanOrEqual(8);
  if (!Number.isFinite(low) || !Number.isFinite(high)) {
    expect(scale.ticks).toEqual([]);
    return;
  }
  expect(scale.ticks.length).toBeGreaterThanOrEqual(2);
  expect(scale.ticks[0]).toBe(scale.max);
  expect(scale.ticks.at(-1)).toBe(scale.min);
  const span = halfGap(scale.max, scale.min);
  // The data lies on the axis, to within a millionth of its span.
  expect(halfGap(scale.min, low)).toBeLessThanOrEqual(span * 1e-6);
  expect(halfGap(high, scale.max)).toBeLessThanOrEqual(span * 1e-6);
  expect(new Set(scale.labels).size).toBe(scale.labels.length);
  scale.ticks.forEach((tick, index) => {
    expect(Number.isFinite(tick)).toBe(true);
    if (index > 0) expect(tick).toBeLessThan(scale.ticks[index - 1]);
    const label = scale.labels[index];
    // Short enough to sit beside a phone-width chart, and read as a number it is the gridline's value.
    expect(label.length).toBeLessThanOrEqual(24);
    expect(label).toMatch(/^-?\d+(\.\d+)?(e-?\d+)?$/);
    expect(Number(label)).toBe(tick);
  });
}

describe("Axis scale at any size", () => {
  it.each([
    0, 1, -1, 1e-30, -1e-30, 4.5e15, 4.6e15, 9.1e15, 1e16, 1e17, 1e25, 1e60, -1e60, 5e-324, Number.MAX_VALUE,
  ])("stops and labels its gridlines truly on a window flat at %d", (value) => {
    const scale = niceScale(value, value, "");
    expectSound(scale, value, value);
  });

  it.each([
    [1e17, 1e17 + 16],
    [-1e-27, 1e-27],
    [-1e-26, 1e-26],
    [-5e-324, 5e-324],
    [0, 5e-324],
    [1e-30, 3e-30],
    [1e60, 1e60 * (1 + 4e-16)],
    [-1e60, 1e60],
    [-1e308, 1e308],
    [-Number.MAX_VALUE, Number.MAX_VALUE],
    [1.7e308, Number.MAX_VALUE],
    [0, 1e-300],
    [10000, 10000.0000001],
  ])("stops and labels its gridlines truly from %d to %d", (low, high) => {
    expectSound(niceScale(low, high, ""), low, high);
  });

  it.each([
    [Number.NaN, 1],
    [1, Number.NaN],
    [0, Number.POSITIVE_INFINITY],
    [Number.NEGATIVE_INFINITY, 0],
    [Number.NEGATIVE_INFINITY, Number.POSITIVE_INFINITY],
  ])("draws no gridlines for %d to %d, which no float can place", (low, high) => {
    expectSound(niceScale(low, high, ""), low, high);
  });

  it("stops and labels its gridlines truly over a random sweep of sizes, signs and spans", () => {
    // A fixed-seed generator, so a failure names the same case every run.
    let seed = 0x2f6e2b1;
    const random = (): number => {
      seed = (seed * 1103515245 + 12345) % 2147483648;
      return seed / 2147483648;
    };
    for (let run = 0; run < 3000; run += 1) {
      const size = 10 ** (random() * 92 - 30);
      const base = (random() < 0.3 ? -1 : 1) * size;
      const kind = random();
      const other =
        kind < 0.2
          ? base
          : kind < 0.5
            ? base + Math.abs(base) * 10 ** (random() * 22 - 20)
            : kind < 0.7
              ? -base * random()
              : (random() < 0.5 ? -1 : 1) * 10 ** (random() * 92 - 30);
      const low = Math.min(base, other);
      const high = Math.max(base, other);
      const scale = niceScale(low, high, "%");
      expectSound({ ...scale, labels: scale.labels.map((label) => label.slice(0, -1)) }, low, high);
    }
  });

  it("writes round labels in full while they are short and in scientific form beyond", () => {
    expect(niceScale(0, 1, "%").labels).toEqual(["1.00%", "0.75%", "0.50%", "0.25%", "0.00%"]);
    expect(niceScale(8200, 10250.5, "").labels).toEqual(["11000", "10000", "9000", "8000"]);
    expect(niceScale(1e60, 1.5e60, "").labels).toEqual(["1.6e60", "1.4e60", "1.2e60", "1e60"]);
    expect(niceScale(-1e-27, 1e-27, "").labels).toEqual(["1e-27", "5e-28", "0", "-5e-28", "-1e-27"]);
  });
});

const HOUR = 3_600_000;
const T0 = 1706745600000; // 2024-02-01 00:00 UTC
const BIG = "1" + "0".repeat(63); // a 64-digit amount
const TOO_BIG = "9".repeat(400); // more digits than a float holds

async function show(rows: TimedEquityRow[], months: TimedEquityMonth[]): Promise<HTMLElement> {
  const trace = rows.map(([bar_ts]) => ({ bar_ts }));
  const equity = {
    job_id: "job-a",
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    series_sha256: "c3".repeat(32),
    rows,
    months,
  };
  const read = vi.fn(async () => ({ status: "loaded" as const, equity }));
  render(<TimedEquity jobId="job-a" trace={trace} read={read} range={null} canZoom={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Show per-bar equity" }));
  await screen.findByTestId("research-timed-equity-readout");
  return screen.getByTestId("research-timed-equity");
}

function expectNoNaN(section: HTMLElement): void {
  for (const node of section.querySelectorAll("svg *")) {
    for (const { name, value } of [...node.attributes]) {
      expect(`${name}=${value}`).not.toMatch(/NaN|Infinity/);
    }
  }
  expect(section.textContent).not.toMatch(/NaN/);
}

function tickLabels(testId: string): string[] {
  return [...screen.getByTestId(testId).querySelectorAll(".kbot-research__equity-curve-tick")].map((tick) => tick.textContent!);
}

describe("Per-bar charts at extreme sizes", () => {
  it.each(["4600000000000000", "100000000000000000", BIG, "0.000000000000000000000000000001"])(
    "draws a one-bar run with %s equity without stalling or drawing NaN",
    async (cash) => {
      const section = await show(
        [[T0, cash, cash, "0"]],
        [{ month: "2024-02", partial: true, gap: false, return_pct: "0" }],
      );
      expectNoNaN(section);
      expect(tickLabels("research-timed-equity-values").every((label) => label.length <= 24)).toBe(true);
      expect(within(section).getByTestId("research-timed-equity-readout-strategy").textContent).toBe(cash);
    },
  );

  it("thins a long 64-digit run to the plot's pixels and keeps its highest and lowest bar", async () => {
    const count = 20_000;
    const rows: TimedEquityRow[] = Array.from({ length: count }, (_, index) => [
      T0 + index * HOUR,
      index === 7777 ? "15" + "0".repeat(62) : index === 12_345 ? "5" + "0".repeat(62) : BIG,
      BIG,
      index === 12_345 ? "50" : "0",
    ]);
    const section = await show(rows, [{ month: "2024-02", partial: false, gap: false, return_pct: "0" }]);
    expectNoNaN(section);
    const plot = screen.getByTestId("research-timed-equity-values").querySelector(".kbot-research__equity-curve-plot")!;
    const ys = screen.getByTestId("research-timed-equity-strategy").getAttribute("points")!.trim().split(" ").map((pair) => pair.split(",")[1]);
    expect(ys.length).toBeLessThanOrEqual(4 * Number(plot.getAttribute("width")));
    expect(new Set(ys).size).toBe(3);
    expect(tickLabels("research-timed-equity-values")).toEqual(["1.5e63", "1.25e63", "1e63", "7.5e62", "5e62"]);
  });

  it("draws equity straddling zero by a hair, and a drawdown of 64 digits", async () => {
    const section = await show(
      [
        [T0, "0.000000000000000000000000001", "1", "0"],
        [T0 + HOUR, "-0.000000000000000000000000001", "1", BIG],
      ],
      [{ month: "2024-02", partial: true, gap: false, return_pct: "-" + BIG }],
    );
    expectNoNaN(section);
    expect(tickLabels("research-timed-equity-losses")[0]).toBe("0%");
    expect(tickLabels("research-timed-equity-losses").at(-1)).toBe("1e63%");
    const tile = screen.getByTestId("research-timed-equity-heatmap").querySelector('[data-month="2024-02"]')!;
    expect(tile.getAttribute("style")).toContain("var(--coral) 40%");
    expect(tile.querySelector(".kbot-timed-equity__month-value")!.textContent).toBe(`-${BIG}.00%`);
  });

  it("leaves out a mark too large for a float, reads it exactly, and still draws the rest", async () => {
    const section = await show(
      [
        [T0, "10000", "10000", "0"],
        [T0 + HOUR, TOO_BIG, "10100", "0"],
        [T0 + 2 * HOUR, "9900", "10050", "1"],
      ],
      [{ month: "2024-02", partial: true, gap: false, return_pct: TOO_BIG }],
    );
    expectNoNaN(section);
    expect(screen.getByTestId("research-timed-equity-strategy").getAttribute("points")!.trim().split(" ")).toHaveLength(2);
    expect(tickLabels("research-timed-equity-values")).toEqual(["10100", "10050", "10000", "9950", "9900"]);
    fireEvent.change(within(section).getByRole("slider", { name: "Inspect bar" }), { target: { value: "1" } });
    expect(screen.getByTestId("research-timed-equity-readout-strategy").textContent).toBe(TOO_BIG);
  });
});
