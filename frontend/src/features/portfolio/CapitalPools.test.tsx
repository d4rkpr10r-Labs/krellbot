import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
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
