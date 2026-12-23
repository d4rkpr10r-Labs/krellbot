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

const both = {spot: "available", events: "available"};
const event = {
  venue: "kalshi", pool_id: "event:kalshi:rain", currency: "USD", status: "recorded",
  cash: "7.5", available: "7.5", reserved: "0", open_cost: "2.5",
  positions: [{ owner: "rain", market: "KXRAIN", quantity: "5", side: "yes", status: "open", cost_basis: "2.5" }],
};
const unpriced = {state: "stale", open_value: null, net_after_fees: null};

async function freshSpotRow() {
  vi.useFakeTimers();
  const position = {...spot.positions[0], valuation: {
    state: "fresh", price: "51000", observed_ms: Date.now() - 1000, fresh_for_ms: 600_000, source: "closed_candle",
  }};
  show(both, [{...spot, positions: [position], valuation: {state: "fresh", open_value: "153", net_after_fees: "7.3"}}]);
  await act(async () => { await Promise.resolve(); });
  const row = screen.getByRole("article");
  expect(row.textContent).toContain("51000 USD");
  expect(row.textContent).toContain("153 USD");
  expect(row.textContent).toContain("7.3 USD");
  return row;
}

function expectExpired(row: HTMLElement) {
  expect(row.textContent).toContain("Stale observation · closed candle from");
  expect(row.textContent).not.toContain("51000 USD");
  expect(row.textContent).not.toContain("153 USD");
  expect(row.textContent).not.toContain("7.3 USD");
}

it("hides open value and result within a second when the clock jumped during sleep", async () => {
  const row = await freshSpotRow();
  vi.setSystemTime(Date.now() + 700_000);
  await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
  expectExpired(row);
});

it.each([
  ["focus", () => window.dispatchEvent(new Event("focus"))],
  ["pageshow", () => window.dispatchEvent(new Event("pageshow"))],
  ["visibilitychange", () => document.dispatchEvent(new Event("visibilitychange"))],
])("rechecks expiry at once on %s", async (_, wake) => {
  const row = await freshSpotRow();
  vi.setSystemTime(Date.now() + 700_000);
  act(() => { wake(); });
  expectExpired(row);
});

it("dates a stale closed candle and renews it at the next bar close", async () => {
  const observed = 1730000000000;
  const position = {...spot.positions[0], valuation: {
    state: "stale", source: "closed_candle", price: null, observed_ms: observed, fresh_for_ms: 0,
  }};
  show(both, [{...spot, positions: [position], valuation: unpriced}]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("Stale observation · closed candle from " +
    new Date(observed).toLocaleString() + " · refresh after the next bar closes");
  expect(row.textContent).not.toContain("market check");
});

it("dates a stale bid and renews it at the next market check", async () => {
  const observed = 1730000000000;
  const position = {...event.positions[0], valuation: {
    state: "stale", source: "held_bid", price: null, observed_ms: observed, fresh_for_ms: 0,
  }};
  show(both, [{...event, positions: [position], valuation: unpriced}]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("Stale observation · bid from " +
    new Date(observed).toLocaleString() + " · refresh after a new market check");
  expect(row.textContent).not.toContain("bar closes");
});

it("names a bid, never a closed candle, on an event row without a valuation", async () => {
  show(both, [event]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("Bid unknown");
  expect(row.textContent).not.toContain("Closed candle");
});

it("keeps a missing bid unknown even when open cost is recorded", async () => {
  const position = {...spot.positions[0], valuation: { state: "unknown", source: "held_bid", price: null }};
  show({spot: "available", events: "available"}, [{...spot, positions: [position]}]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("Bid unknown");
  expect(row.textContent).toContain("145 USD");
});
