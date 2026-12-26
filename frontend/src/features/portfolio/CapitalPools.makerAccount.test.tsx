/**
 * A forward maker account (ADR 1012) belongs to a market, not a revision. Paper risk names it by its kind and the
 * start of its account id, values it at the best bid of the last recorded book a step read, and says that only a
 * step reading a newer book refreshes a stale bid.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.clear();
});

async function show(pools: unknown[]) {
  const sources = { spot: "available", events: "available", forward: "available" };
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ schema_version: "1", mode: "paper", sources, pools }) })));
  render(<CapitalPools refreshKey={0} />);
  fireEvent.click(screen.getByTestId("capital-pools-toggle"));
  await act(async () => { await Promise.resolve(); });
}

const id = "127f607e5969" + "e".repeat(52);
const bid = (state: string) => state === "fresh"
  ? { state, price: "100", observed_ms: Date.now() - 1000, fresh_for_ms: 600_000, source: "held_bid" }
  : { state, price: null, observed_ms: 1_700_000_000_000, fresh_for_ms: 0, source: "held_bid" };
// 1 ETH bought at 99, with a bid of 1 at 99 holding 100.188 USD back, as paper exposure reports a maker account.
const maker = {
  venue: "coinbase", pool_id: "forward:maker:" + id, currency: "USD", status: "recorded",
  cash: "899.812", available: "799.624", reserved: "100.188", open_cost: "99", realized_after_fees: "-1.188",
  positions: [{ owner: "maker-quotes", market: "ETH-USD", quantity: "1", side: "ETH", status: "open",
    cost_basis: "99", mark: { price: "100", observed_ms: 1 } }],
};

it("names a maker account by its kind and the start of its account id, never as a revision", async () => {
  vi.useFakeTimers();
  await show([{ ...maker, positions: [{ ...maker.positions[0], valuation: bid("fresh") }],
    valuation: { state: "fresh", open_value: "100", net_after_fees: "-0.188" } }]);
  const row = screen.getByRole("article", { name: "coinbase · Maker forward paper account · account 127f607e5969 · USD" });
  expect(row.textContent).not.toContain(id);
  expect(row.textContent).not.toContain("revision");
  expect(row.textContent).toContain("Reserved for orders100.188 USD");
  expect(row.textContent).toContain("Open cost99 USD");
  expect(row.textContent).toContain("Observed open value100 USD");
  expect(row.textContent).toContain("ETH-USD · maker-quotes · 1 ETH");
  expect(row.textContent).toContain("Bid · 100 USD");
});

it("names a flat maker account whose bid holds cash back the same way", async () => {
  await show([{ ...maker, available: "799.624", open_cost: "0", positions: [],
    valuation: { state: "fresh", open_value: "0", net_after_fees: "0" } }]);
  expect(screen.getByRole("article", { name: "coinbase · Maker forward paper account · account 127f607e5969 · USD" }))
    .toBeTruthy();
});

it("says a maker account's stale bid refreshes only when a step reads a newer book", async () => {
  vi.useFakeTimers();
  await show([{ ...maker, positions: [{ ...maker.positions[0], valuation: bid("stale") }],
    valuation: { state: "stale", open_value: null, net_after_fees: null } }]);
  const row = screen.getByRole("article");
  expect(row.textContent).toMatch(/Stale observation · bid from .* · refresh after a step reads a newer book$/);
  expect(row.textContent).not.toContain("market check");
  expect(row.textContent).not.toContain("bar");
});

it("says a maker account is valued from the last recorded book a step read, not from bars sent to it", async () => {
  await show([]);
  expect(screen.getByText(/^A forward paper account has its own cash/).textContent).toContain(
    "A maker account is valued instead at the best bid of the last recorded book a step read.",
  );
});
