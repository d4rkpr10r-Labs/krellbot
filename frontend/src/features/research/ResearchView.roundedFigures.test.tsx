import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ResearchCosts } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Research rounds computed figures for the screen only (M39.41): every
 * percentage shows two places, rounded half to even on its digits (total
 * return and max drawdown keep the receipt's exact value in a `title`),
 * money rounds to cents ("under 0.01" when it rounds to zero but is not),
 * and chart axes carry the precision their step needs. The receipt and the
 * exports keep every digit. Fixture numbers only, never market performance.
 */

afterEach(cleanup);

const metrics = {
  total_return_pct: -10.08598743856209,
  cagr_pct: 5,
  max_drawdown_pct: 17.993412198450123,
  per_year: { "2023": 2.675 },
  trade_count: 3,
  exposure_pct: 66.66666666666666,
  buy_and_hold: { total_return_pct: 0.125, cagr_pct: -0.004, per_year: { "2023": -1 } },
};

const receipt: Record<string, unknown> = {
  engine_version: "0.9.5",
  pack_sha256: "abc",
  data_manifest_sha256: "feedface",
  venue: "kraken",
  pair: "SOLUSD",
  tf: "1h",
  from: "2023-01-01",
  to: "2023-12-31",
  fee_bps: 10,
  slippage_bps: 5,
  slippage_mult: 1.0,
  metrics,
  equity_curve: [0, 4.25],
};

const costs: ResearchCosts = {
  fee_model: "taker, per side",
  fee_bps: 10,
  slippage_bps: 5,
  slippage_mult: 1.0,
  starting_cash: "1000",
  fill_count: 1,
  total_fees: "0.0040",
  net_return_pct: "5",
  gross_return_pct: "-0.0049",
  stressed: { factor: 2, fee_bps: 20, slippage_bps: 10, slippage_mult: 1.0, return_pct: "2.675" },
};

function makeClient(): ResearchClient {
  const stored: StoredResult = { legacy_receipt: receipt, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-rounded", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "job-rounded", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getCosts: vi.fn().mockResolvedValue(costs),
  };
}

async function showResult(): Promise<HTMLElement> {
  render(<ResearchView client={makeClient()} />);
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "fixtures/synthetic.csv" } });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  return await screen.findByTestId("research-result");
}

function text(testId: string): string {
  return screen.getByTestId(testId).textContent ?? "";
}

describe("Research shows computed figures rounded for the screen", () => {
  it("rounds total return and max drawdown to two places, with the receipt's exact value in the title", async () => {
    await showResult();
    const drawdown = screen.getByTestId("research-result-max-drawdown");
    expect(drawdown.textContent).toBe("17.99%");
    expect(drawdown.getAttribute("title")).toBe("17.993412198450123%");
    const total = screen.getByTestId("research-result-total-return-pct");
    expect(total.textContent).toBe("-10.09");
    expect(total.getAttribute("title")).toBe("-10.08598743856209");
  });

  it("shows CAGR, exposure, buy and hold and per-year results with exactly two places", async () => {
    await showResult();
    expect(text("research-result-cagr-pct")).toBe("5.00");
    expect(text("research-result-exposure-pct")).toBe("66.67");
    expect(text("research-result-buy-and-hold-return-pct")).toBe("0.12");
    expect(text("research-result-buy-and-hold-cagr-pct")).toBe("0.00");
    // 2.675 rounds on its digits to 2.68; a float's toFixed would say 2.67.
    expect(text("research-per-year-2023-strategy")).toBe("2.68");
    expect(text("research-per-year-2023-buy-and-hold")).toBe("-1.00");
  });

  it("rounds the cost figures to cents and two-place percentages, keeping exact fees in the title", async () => {
    const result = await showResult();
    const panel = within(result).getByTestId("research-costs");
    fireEvent.click(within(panel).getByRole("button", { name: /show cost figures/i }));

    const fees = await within(panel).findByTestId("research-costs-total-fees");
    expect(fees.textContent).toBe("under 0.01");
    expect(fees.getAttribute("title")).toBe("0.0040");
    expect(text("research-costs-net-return")).toBe("5.00%");
    expect(text("research-costs-gross-return")).toBe("0.00%");
    expect(text("research-costs-stressed-return")).toBe("2.68%");
  });

  it("labels the equity curve's axis and name to two places", async () => {
    await showResult();
    const svg = screen.getByTestId("research-equity-curve-svg");
    expect(Array.from(svg.querySelectorAll(".kbot-research__equity-curve-tick")).map((t) => t.textContent)).toEqual([
      "4.25%",
      "2.13%",
      "0.00%",
    ]);
    expect(svg.getAttribute("aria-label")).toBe("Equity curve, 2 points from 0.00% to 4.25%");
  });
});
