import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.clear();
});

function show(sources: Record<string, string>, pools: unknown[]) {
  const read = vi.fn(async () => ({ ok: true, json: async () => ({schema_version: "1", mode: "paper", sources, pools}) }));
  vi.stubGlobal("fetch", read);
  render(<CapitalPools refreshKey={0} />);
  fireEvent.click(screen.getByTestId("capital-pools-toggle"));
  return read;
}

const account = {
  venue: "kraken", pool_id: "forward:grid:" + "a".repeat(64), currency: "USD", status: "recorded",
  cash: "360", available: "360", reserved: "0", open_cost: "40",
  positions: [{ owner: "trend-follow", market: "SUIUSD", quantity: "4", side: "SUI", status: "open", cost_basis: "40" }],
};

it("says forward paper accounts are unavailable rather than that there are none", async () => {
  show({spot: "available", events: "available", forward: "unavailable"}, []);
  expect(await screen.findByText("Forward paper accounts unavailable.")).toBeTruthy();
  expect(screen.queryByText(/No paper accounts/)).toBeNull();
});

it("lists a forward account with its own closed bar and no warning", async () => {
  vi.useFakeTimers();
  const position = {...account.positions[0], valuation: {
    state: "fresh", price: "11", observed_ms: Date.now() - 1000, fresh_for_ms: 600_000, source: "closed_candle",
  }};
  show({spot: "available", events: "available", forward: "available"},
    [{...account, positions: [position], valuation: {state: "fresh", open_value: "44", net_after_fees: "4"}}]);
  await act(async () => { await Promise.resolve(); });
  const row = screen.getByRole("article");
  expect(row.textContent).toContain("Closed candle · 11 USD");
  expect(row.textContent).toContain("Paper result after fees4 USD");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("says a stale forward account refreshes when its next bar is sent", async () => {
  const position = {...account.positions[0], valuation: {
    state: "stale", price: null, observed_ms: 1_700_000_000_000, fresh_for_ms: 0, source: "closed_candle",
  }};
  show({spot: "available", events: "available", forward: "available"},
    [{...account, positions: [position], valuation: {state: "stale", open_value: null, net_after_fees: null}}]);
  const row = await screen.findByRole("article");
  expect(row.textContent).toContain("refresh after the next bar is sent");
  expect(row.textContent).not.toContain("the next bar closes");
});

it("still finds no accounts in a home without forward accounts", async () => {
  show({spot: "available", events: "available"}, []);
  expect(await screen.findByText("No paper accounts found.")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});
