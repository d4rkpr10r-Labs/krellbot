import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PaperPortfolio } from "./PaperPortfolio";

const spot = {
  kind: "spot", venue: "kraken", market: "XXBTZUSD", run_id: "starter-dual-ma-crossover",
  quantity: "0.001", unit: "BTC", quote: "USD", cost_basis: "65.01", fees: "0.3", realized_pnl: "1.2",
  state: "paused", status: "open", confirmed: true,
};
const contract = {
  ...spot, kind: "event_contract", venue: "kalshi", market: "WEATHER:TEST", run_id: "forecast",
  quantity: "3", unit: "NO", cost_basis: "0.15", fees: "0.01", realized_pnl: "0",
  state: "stopped", status: "pending",
};
const settled = {
  ...contract, venue: "polymarket", market: "123", run_id: "final", status: "settled", quantity: "0",
  cost_basis: "0", realized_pnl: "1.77", quote: "pUSD",
};
const data = {
  mode: "paper", incomplete: [], positions: [spot, contract, settled],
  totals: [
    { quote: "USD", cost_basis: "65.16", realized_pnl: "1.2", fees: "0.31" },
    { quote: "pUSD", cost_basis: "0", realized_pnl: "1.77", fees: "0.01" },
  ],
};
const props = { onOpenSpot: vi.fn(), onOpenContract: vi.fn(), refreshKey: 0 };
function toggle() {
  fireEvent.click(screen.getByRole("button", { name: "Paper portfolio" }));
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("reads only when opened and links a stopped holding and a paused spot position to the correct detail", async () => {
  const fetch = vi.fn(async () => Response.json(data));
  vi.stubGlobal("fetch", fetch);
  render(<PaperPortfolio {...props} />);
  expect(fetch).not.toHaveBeenCalled();
  toggle();
  await screen.findByText("Open and pending (2)");
  expect(fetch).toHaveBeenCalledWith("/api/v1/portfolio/positions",
    expect.objectContaining({ credentials: "same-origin", cache: "no-store" }));
  expect(screen.getByText("65.16 USD")).toBeTruthy();
  expect(screen.getByText("Dual moving average")).toBeTruthy();
  const link = screen.getByRole("link", { name: "Kalshi · WEATHER:TEST" });
  const holding = within(link.closest("li")!);
  expect(holding.getByText("pending · Run stopped")).toBeTruthy();
  expect(holding.getByText("3 NO")).toBeTruthy();
  fireEvent.click(link);
  expect(props.onOpenContract).toHaveBeenCalledWith("/?view=markets&provider=kalshi&market=WEATHER%3ATEST");
  fireEvent.click(screen.getByText("Closed and settled (1)"));
  expect(screen.getByText("Polymarket · 123")).toBeTruthy();
  fireEvent.click(screen.getByRole("link", { name: "Kraken · BTC/USD" }));
  expect(props.onOpenSpot).toHaveBeenCalledWith("/?view=workstation&venue=kraken&pair=XXBTZUSD", "kraken", "XXBTZUSD");
  expect(screen.getByRole("button", { name: "Paper portfolio" }).getAttribute("aria-expanded")).toBe("false");
});

it("discloses missing evidence without inventing zero balances, and rereads after commands", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ ...data, mode: "live" }))
    .mockResolvedValueOnce(Response.json({ ...data, positions: [], totals: [], incomplete: ["prediction_markets"] }))
    .mockResolvedValueOnce(Response.json({ ...data, positions: [], totals: [] }));
  vi.stubGlobal("fetch", fetch);
  const view = render(<PaperPortfolio {...props} />);
  toggle();
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByText("65.16 USD")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Refresh portfolio" }));
  await screen.findByText(/Incomplete records for prediction markets/);
  expect(screen.queryByText("No open paper positions.")).toBeNull();
  view.rerender(<PaperPortfolio {...props} refreshKey={1} />);
  expect(await screen.findByText("No open paper positions.")).toBeTruthy();
  expect(screen.queryByText(/0\.00 USD/)).toBeNull();
});
