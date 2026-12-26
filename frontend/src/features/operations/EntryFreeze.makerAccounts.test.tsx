/**
 * "Committed before freeze" lists a forward maker account (ADR 1012) like any other forward account. While one is
 * listed, a line says that it steps on recorded books rather than bars: during a freeze each step cancels its bid,
 * its offer still sells, and a close cancels both quotes and sells into the bids of later books.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

const FREEZE = "/api/v1/operations/entry-freeze";
const COMMITTED = FREEZE + "/committed";
const MAKER = {
  kind: "maker", venue: "coinbase", markets: ["ETH-USD"], status: "active",
  holdings: [{ market: "ETH-USD", asset: "ETH", quantity: "1" }], currency: "USD", reserved: "100.188",
};
const GRID = {
  kind: "grid", venue: "kraken", markets: ["SUIUSD"], status: "active",
  holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "4.00000000" }], currency: "USD", reserved: "40.00000000",
};

function answers(body: unknown) {
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === FREEZE) return Promise.resolve(Response.json({ engaged: true, generation: 4 }));
    if (path === COMMITTED) return Promise.resolve(Response.json(body));
    throw new Error("Unexpected route " + path);
  }));
}

async function settle() {
  await act(async () => { await vi.advanceTimersByTimeAsync(0); });
}

async function openReceipts() {
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>);
  await settle();
  const banner = screen.getByTestId("entry-freeze-banner");
  const details = banner.querySelector("details")!;
  details.open = true;
  fireEvent(details, new Event("toggle"));
  await settle();
  return banner;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it("lists a maker account and says what a freeze and a close do to its quotes", async () => {
  answers({ generation: 4, arms: 0, markets: [], forward: [MAKER, { ...MAKER, markets: ["BTC-USD"], holdings: [],
    reserved: "200.376" }] });
  const banner = await openReceipts();
  const list = within(banner).getByRole("list", { name: "Forward paper accounts" });
  expect(within(list).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "maker · coinbase · ETH-USD · running · holds 1 ETH · 100.188 USD held back for a resting buy",
    "maker · coinbase · BTC-USD · running · holds nothing · 200.376 USD held back for a resting buy",
  ]);
  expect(within(banner).getByText(/^A maker account/).textContent).toBe(
    "A maker account moves only when you step it, on recorded books rather than bars. During a freeze each " +
    "step cancels its bid before reading the book while its offer still sells, and a close cancels both quotes, " +
    "then sells into the bids later books show.",
  );
});

it("adds nothing about maker accounts while none is listed", async () => {
  answers({ generation: 4, arms: 0, markets: [], forward: [GRID] });
  const banner = await openReceipts();
  expect(within(banner).getAllByRole("listitem")).toHaveLength(1);
  expect(within(banner).queryByText(/maker account/)).toBeNull();
});
