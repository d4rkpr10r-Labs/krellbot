/**
 * Paper charts label each axis to the precision the step between its ticks
 * needs, no more (M39.41): "-0.31 / -2.78 / -5.26", never "-0.3100 /
 * -5.2566", and never "-0". Fixture numbers only, not market performance.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PaperPnlPositionChart } from "./PaperPnlPositionChart";
import type { PaperChart } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function chart(pnl: string[], qty: string[]): PaperChart {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: "sol-breakout",
    starting_cash: "1000",
    pnl: pnl.map((value, i) => ({ ts_ms: i + 1, value })),
    position: qty.map((value, i) => ({ ts_ms: i + 1, qty: value })),
    marks: [],
  };
}

async function ticks(body: PaperChart, testId: string): Promise<string[]> {
  render(<PaperPnlPositionChart client={{ getChart: vi.fn().mockResolvedValue(body) }} armed />);
  const svg = await screen.findByTestId(`${testId}-svg`);
  return Array.from(svg.querySelectorAll(".kbot-paper-chart__tick")).map((tick) => tick.textContent ?? "");
}

describe("paper chart axis labels", () => {
  it("labels a P&L axis to the step's precision, not four fixed places", async () => {
    expect(await ticks(chart(["-0.31", "-5.2566"], ["1"]), "paper-pnl-chart")).toEqual(["-0.31", "-2.78", "-5.26"]);
  });

  it("drops places a wide step does not need and never shows -0", async () => {
    expect(await ticks(chart(["-0.4", "1999.6"], ["1"]), "paper-pnl-chart")).toEqual(["2000", "1000", "0"]);
  });

  it("labels a flat line at its own value, padded one unit either side", async () => {
    expect(await ticks(chart(["0", "0"], ["26.56026", "26.56026"]), "paper-position-chart")).toEqual([
      "27.56026",
      "26.56026",
      "25.56026",
    ]);
  });
});
