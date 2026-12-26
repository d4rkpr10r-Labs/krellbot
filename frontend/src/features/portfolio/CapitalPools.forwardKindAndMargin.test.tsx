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

const revision = "c0ffee" + "1".repeat(58);
const fresh = () => ({ state: "fresh", price: "110", observed_ms: Date.now() - 1000, fresh_for_ms: 600_000, source: "closed_candle" });
// A short of 20 BTC that posted 500 of margin, worth 300 at its last mark (as paper exposure reports it).
const margin = {
  venue: "binance", pool_id: "forward:margin:" + revision, currency: "USDT", status: "recorded",
  cash: "500", available: "500", reserved: "0", open_cost: "500", realized_after_fees: "0",
  positions: [{ owner: "isolated-margin", market: "BTCUSDT", quantity: "20", side: "BTC short", status: "open",
    cost_basis: "500", collateral: "300", mark: { price: "110", observed_ms: 1 } }],
};

it("names a forward account by its kind and plan, with a short revision, never the whole id", async () => {
  vi.useFakeTimers();
  await show([{ ...margin, positions: [{ ...margin.positions[0], valuation: fresh() }],
    valuation: { state: "fresh", open_value: "300", net_after_fees: "-200" } }]);
  const row = screen.getByRole("article", { name: "binance · Margin forward paper account · isolated-margin · revision c0ffee111111 · USDT" });
  expect(screen.getByRole("heading", { name: /Margin forward paper account/ })).toBeTruthy();
  expect(row.textContent).not.toContain(revision);
  // A margin account posts margin and is worth its collateral at its last mark, not a closed trade candle.
  expect(row.textContent).toContain("Margin posted500 USDT");
  expect(row.textContent).toContain("Collateral at last mark300 USDT");
  expect(row.textContent).toContain("Paper result after fees-200 USDT");
  expect(row.textContent).toContain("BTCUSDT · isolated-margin · 20 BTC short");
  expect(row.textContent).toContain("Mark · 110 USDT");
  expect(row.textContent).not.toContain("Closed candle");
  expect(row.textContent).not.toContain("Open cost");
  // Paper exposure gives no uncovered loss, so none is shown here.
  expect(row.textContent).not.toMatch(/uncovered/i);
});

it("names a flat forward account by its kind and the start of its revision", async () => {
  await show([{ ...margin, pool_id: "forward:grid:" + revision, venue: "kraken", currency: "USD", open_cost: "0",
    positions: [], valuation: { state: "fresh", open_value: "0", net_after_fees: "4" } }]);
  const row = screen.getByRole("article", { name: "kraken · Grid forward paper account · revision c0ffee111111 · USD" });
  expect(row.textContent).toContain("Open cost0 USD");
  expect(row.textContent).toContain("Observed open value0 USD");
});

it("says when a margin account's last mark has gone stale and that the next bar sent refreshes it", async () => {
  vi.useFakeTimers();
  await show([{ ...margin, positions: [{ ...margin.positions[0], valuation: { ...fresh(), state: "stale", price: null } }],
    valuation: { state: "stale", open_value: null, net_after_fees: null } }]);
  const row = screen.getByRole("article");
  expect(row.textContent).toContain("Collateral at last markUnknown");
  expect(row.textContent).toMatch(/Stale observation · mark from .* · refresh after the next bar is sent/);
});

it("names a pool whose id holds no forward account's revision as it names any other pool", async () => {
  const id = "C0FFEE" + "1".repeat(58);  // Not lowercase hex, so not a revision.
  await show([{ ...margin, pool_id: "forward:grid:" + id, venue: "kraken", currency: "USD", open_cost: "0", positions: [],
    valuation: { state: "fresh", open_value: "0", net_after_fees: "0" } }]);
  expect(screen.getByRole("article", { name: "kraken · " + id + " · USD" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: /forward paper account/ })).toBeNull();
});
