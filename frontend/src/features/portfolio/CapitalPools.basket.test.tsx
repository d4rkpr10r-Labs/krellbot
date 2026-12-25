import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.clear();
});

function show(pools: unknown[]) {
  const sources = {spot: "available", events: "available", forward: "available"};
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({schema_version: "1", mode: "paper", sources, pools}) })));
  render(<CapitalPools refreshKey={0} />);
  fireEvent.click(screen.getByTestId("capital-pools-toggle"));
}

function close(price: string, state = "fresh") {
  return state === "fresh"
    ? {state, price, observed_ms: Date.now() - 1000, fresh_for_ms: 600_000, source: "closed_candle"}
    : {state, price: null, observed_ms: Date.now() - 900_000, fresh_for_ms: 0, source: "closed_candle"};
}

// One forward basket started with 1,000 USD: one cash balance and a position for each asset it holds.
function basket(btc: object, eth: object, valuation: object) {
  return {
    venue: "kraken", pool_id: "forward:basket:" + "b".repeat(64), currency: "USD", status: "recorded",
    cash: "548.83", available: "548.83", reserved: "0", open_cost: "450", realized_after_fees: "-1.17",
    positions: [
      {owner: "mode-rebalance", market: "BTCUSD", side: "BTC", quantity: "30", cost_basis: "300", status: "open", valuation: btc},
      {owner: "mode-rebalance", market: "ETHUSD", side: "ETH", quantity: "30", cost_basis: "150", status: "open", valuation: eth},
    ],
    valuation,
  };
}

it("lists each asset a forward basket holds in one pool, each at its own close", async () => {
  vi.useFakeTimers();
  show([basket(close("20"), close("5"), {state: "fresh", open_value: "750", net_after_fees: "298.83"})]);
  await act(async () => { await Promise.resolve(); });
  const pool = screen.getByRole("article");
  const [btc, eth] = within(pool).getAllByRole("listitem");
  expect(btc.textContent).toContain("BTCUSD · mode-rebalance · 30 BTC");
  expect(btc.textContent).toContain("Closed candle · 20 USD");
  expect(eth.textContent).toContain("ETHUSD · mode-rebalance · 30 ETH");
  expect(eth.textContent).toContain("Closed candle · 5 USD");
  expect(pool.textContent).toContain("Reserved for orders0 USD");
  expect(pool.textContent).toContain("Open cost450 USD");
  expect(pool.textContent).toContain("Observed open value750 USD");
  expect(pool.textContent).toContain("Paper result after fees298.83 USD");
});

it("gives a forward basket no value while any of its closes is stale", async () => {
  show([basket(close("20"), close("5", "stale"), {state: "stale", open_value: null, net_after_fees: null})]);
  const pool = await screen.findByRole("article");
  expect(pool.textContent).toContain("30 BTC");
  expect(pool.textContent).toContain("30 ETH");
  expect(pool.textContent).toContain("Observed open valueUnknown");
  expect(pool.textContent).toContain("Paper result after feesUnknown");
  expect(pool.textContent).toContain("refresh after the next bar is sent");
});
