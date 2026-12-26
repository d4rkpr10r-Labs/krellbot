/**
 * Under "Forward paper accounts", a margin account's row names its position by
 * size and side, with no cash held back. While one is listed, a sentence after
 * the paragraph for every account says what differs for it: a freeze stops a
 * new short or long, and its stop, exit or close buys a short back or sells a
 * long. Without a margin account the list reads as before.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

const FREEZE = "/api/v1/operations/entry-freeze";
const COMMITTED = FREEZE + "/committed";
const MARGIN = "A margin account opens no new short or long during a freeze, and its stop, exit or close buys a " +
  "short back or sells a long.";
const EVERY_ACCOUNT = "These hold something now or hold cash back for a resting buy. A freeze stops their new buys, so " +
  "a resting buy cannot fill while it lasts. It does not close what they hold: their sales, stops and exits continue " +
  "on each bar you send, and a close still sells their holdings from the next bar.";

// As the server lists them: a margin account's head holds its side in the asset and never holds cash back.
const SHORT = {
  kind: "margin", venue: "binance", markets: ["BTCUSDT"], status: "active",
  holdings: [{ market: "BTCUSDT", asset: "BTC short", quantity: "0.5" }], currency: "USDT", reserved: "0",
};
const LONG = {
  kind: "margin", venue: "binance", markets: ["ETHUSDT"], status: "closing",
  holdings: [{ market: "ETHUSDT", asset: "ETH long", quantity: "2.25" }], currency: "USDT", reserved: "0",
};
const GRID = {
  kind: "grid", venue: "kraken", markets: ["SUIUSD"], status: "active",
  holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "4.00000000" }], currency: "USD", reserved: "40.00000000",
};

function answers(forward: unknown[]) {
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === FREEZE) return Promise.resolve(Response.json({ engaged: true, generation: 4 }));
    if (path === COMMITTED) return Promise.resolve(Response.json({ generation: 4, arms: 0, markets: [], forward }));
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

it("names a margin account's short by size and side and says its close buys the short back", async () => {
  answers([SHORT]);
  const banner = await openReceipts();
  const list = within(banner).getByRole("list", { name: "Forward paper accounts" });
  expect(within(list).getByRole("listitem").textContent).toBe("margin · binance · BTCUSDT · running · holds 0.5 BTC short");
  const every = within(banner).getByText(/^These hold something now/);
  expect(every.textContent).toBe(EVERY_ACCOUNT);
  // The margin sentence follows the paragraph it qualifies, before the list, and is no list row.
  const margin = within(banner).getByText(MARGIN);
  expect(margin.tagName).toBe("P");
  expect(every.nextElementSibling).toBe(margin);
  expect(margin.nextElementSibling).toBe(list);
});

it("says it once for every margin account listed beside a grid", async () => {
  answers([GRID, SHORT, LONG]);
  const banner = await openReceipts();
  const list = within(banner).getByRole("list", { name: "Forward paper accounts" });
  expect(within(list).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "grid · kraken · SUIUSD · running · holds 4.00000000 SUI · 40.00000000 USD held back for a resting buy",
    "margin · binance · BTCUSDT · running · holds 0.5 BTC short",
    "margin · binance · ETHUSDT · close requested · holds 2.25 ETH long",
  ]);
  expect(within(banner).getAllByText(MARGIN)).toHaveLength(1);
  expect(within(banner).getByText(/^These hold something now/).textContent).toBe(EVERY_ACCOUNT);
});

it("says nothing about margin when no margin account is listed", async () => {
  answers([GRID]);
  const banner = await openReceipts();
  expect(within(banner).getByText(/^These hold something now/).textContent).toBe(EVERY_ACCOUNT);
  expect(within(banner).queryByText(/margin/i)).toBeNull();
});
