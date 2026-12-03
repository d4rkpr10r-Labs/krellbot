import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionRunsPanel } from "./PaperMarkets";

const run = {
  run_id: "test", provider: "kalshi", market_id: "fixture", capital: "50", source: "unit fixture",
  minimum_edge: "0.01", probability_yes: "0.5", as_of_ms: 1, expires_at_ms: 100, last_check_ms: 0,
  state: "armed", last_decision: null, account: {
    cash: "50", available: "50", reserved: "0", fees: "0", realized_pnl: "0", positions: [], orders: [],
  },
};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.sessionStorage.clear(); });

it("leaves the ledger idle until opened, then reuses the tick request ID after an uncertain response", async () => {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path, opts) => {
    if (path === "/api/v1/prediction-paper/runs") return Response.json({ runs: [run] });
    if (path !== "/api/v1/prediction-paper/tick") throw new Error("Unexpected route");
    requests.push(JSON.parse(opts.body).request_id);
    if (requests.length === 1) throw new Error("Connection interrupted");
    return Response.json(run);
  }));
  render(<PredictionRunsPanel />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Prediction paper runs" }));
  fireEvent.click(await screen.findByRole("button", { name: "Check market now" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Connection interrupted/);
  fireEvent.click(screen.getByRole("button", { name: "Check market now" }));
  await waitFor(() => expect(requests.length).toBe(2));
  expect(requests[0]).toBeTruthy();
  expect(requests[1]).toBe(requests[0]);
  await waitFor(() => expect(window.sessionStorage.getItem("krellbot.prediction-paper.pending-tick.test")).toBeNull());
});

it("keeps paused and stopped positions available for settlement checks", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ runs: [{ ...run, state: "stopped",
    last_decision: { status: "settled", reason: "observe_position" },
    account: { ...run.account, positions: [{ leg: "yes", quantity: "0", cost_basis: "0", status: "settled",
      payout: "8.75", settled_quantity: "8.75", evidence: { result: "yes", observed_ms: 123000 } }] },
  }] })));
  render(<PredictionRunsPanel initiallyOpen />);
  expect(await screen.findByRole("button", { name: "Check market now" })).toBeDefined();
  expect(screen.queryByText("Resume entries")).toBeNull();
  fireEvent.click(screen.getByText("Positions (1)"));
  expect(screen.getByText(/Payout 8.75/)).toBeDefined();
});
