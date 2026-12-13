import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.clear();
});

const spot = {
  venue: "kraken", pool_id: "spot:kraken", currency: "USD", status: "matches",
  cash: "850.19", available: "850.19", reserved: null, open_cost: "145",
  positions: [{ owner: "trend", market: "BTCUSD", quantity: "0.003", side: "BTC", status: "open", cost_basis: "145" }],
};

function show(sources: Record<string, string>, pools: unknown[]) {
  const read = vi.fn(async () => ({ ok: true, json: async () => ({schema_version: "1", mode: "paper", sources, pools}) }));
  vi.stubGlobal("fetch", read);
  render(<CapitalPools refreshKey={0} />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("capital-pools-toggle"));
  return read;
}

it("keeps cash and open cost under each wallet, including two USD pools", async () => {
  const event = { ...spot, pool_id: "event:kalshi:rain", venue: "kalshi", available: "6.5", reserved: "1", cash: "7.5", open_cost: "2.5", positions: [] };
  const token = { ...event, pool_id: "event:polymarket:wind", venue: "polymarket", currency: "pUSD" };
  const fetch = show({spot: "available", events: "available"}, [spot, event, token]);
  const rows = await screen.findAllByRole("article");
  expect(rows).toHaveLength(3);
  expect(within(rows[0]).getByText("850.19 USD")).toBeTruthy();
  expect(rows[0].textContent).toContain("BTCUSD");
  expect(rows[1].textContent).toContain("6.5 USD");
  expect(rows[1].textContent).toContain("1 USD");
  expect(rows[2].textContent).toContain("2.5 pUSD");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("keeps missing balances and unavailable sources distinct from empty accounts", async () => {
  show({spot: "available", events: "unavailable"}, [{...spot, available:null, cash:null, open_cost:null, status:"unchecked"}]);
  expect((await screen.findByRole("article")).textContent).toContain("Unknown");
  expect(screen.getByText(/Event accounts unavailable/)).toBeTruthy();
  expect(screen.queryByText(/No paper accounts/)).toBeNull();
});

it("shows observed values only until their expiry, then drops both price and net", async () => {
  vi.useFakeTimers();
  const position = {...spot.positions[0], valuation: {
    state: "fresh", price: "51000", observed_ms: 1730000000000, fresh_for_ms: 75, source: "closed_candle",
  }};
  const valuation = {state: "fresh", open_value: "153", net_after_fees: "7.3"};
  show({spot: "available", events: "available"}, [{...spot, positions: [position], valuation}]);
  await act(async () => { await Promise.resolve(); });
  const row = screen.getByRole("article");
  expect(row.textContent).toContain("Closed candle");
  expect(row.textContent).toContain("51000 USD");
  expect(row.textContent).toContain("7.3 USD");
  await act(async () => { await vi.advanceTimersByTimeAsync(75); });
  expect(screen.getByText(/Stale observation/)).toBeTruthy();
  expect(row.textContent).not.toContain("51000 USD");
  expect(row.textContent).not.toContain("7.3 USD");
});

it("keeps a missing bid unknown even when open cost is recorded", async () => {
  const position = {...spot.positions[0], valuation: { state: "unknown", source: "held_bid", price: null }};
  show({spot: "available", events: "available"}, [{...spot, positions: [position]}]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("Bid unknown");
  expect(row.textContent).toContain("145 USD");
});

it("distinguishes submitted marks and collateral from venue wallet prices", async () => {
  const position={...spot.positions[0],side:"short BTC",valuation:{
    state:"fresh",price:"100",observed_ms:1700000000000,fresh_for_ms:60000,source:"submitted_mark",
  }};
  show({spot:"available",events:"available"},[{...spot,pool_id:"forward:margin:"+"a".repeat(64),positions:[position]}]);
  const row=await screen.findByRole("article");
  expect(row.textContent).toContain("Submitted mark");
  expect(row.textContent).toContain("Isolated collateral");
});
