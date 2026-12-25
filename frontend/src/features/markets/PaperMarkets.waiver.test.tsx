import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionRunsPanel } from "./PaperMarkets";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shows why a waived paper order carried no trade fee", async () => {
  const order = { coid: "one", status: "filled", intent: "buy_yes", requested: "1", filled: "1",
    unfilled: "0", fee: "0", fee_model: "kalshi-fees-2026-12-13", fills: [], cash_change: "-0.5",
    fee_schedule: { waiver_until_ms: "1796256060000" } };
  const run = { run_id: "test", provider: "kalshi", market_id: "fixture", capital: "50",
    minimum_edge: "0.01", probability_yes: "0.6", as_of_ms: 1, expires_at_ms: 100,
    state: "armed", last_decision: null, account: { cash: "49.5", available: "49.5",
      reserved: "0", fees: "0", realized_pnl: "0", positions: [], orders: [order] } };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ runs: [run] })));
  render(<PredictionRunsPanel initiallyOpen />);
  fireEvent.click(await screen.findByText("Paper order receipts (1)"));
  expect(screen.getByText(/Kalshi waived the trade fee until/)).toBeDefined();
});
