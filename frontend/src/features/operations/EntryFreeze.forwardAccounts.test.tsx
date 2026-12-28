/**
 * "Committed before freeze" lists each forward paper account that still holds
 * something or holds cash back for a resting buy, in plain words and with its
 * exact amounts. It says that a freeze stops their new buys and closes
 * nothing. Any kind of account reads the same way, and one row it cannot read
 * makes the whole report unavailable.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

const FREEZE = "/api/v1/operations/entry-freeze";
const COMMITTED = FREEZE + "/committed";
const UNAVAILABLE = "Receipts unavailable. Review the run history before taking action.";

const GRID = {
  kind: "grid", venue: "kraken", markets: ["SUIUSD"], status: "active",
  holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "4.00000000" }], currency: "USD", reserved: "40.00000000",
};
const BASKET = {
  kind: "basket", venue: "kraken", markets: ["BTCUSD", "ETHUSD"], status: "closing",
  holdings: [
    { market: "BTCUSD", asset: "BTC", quantity: "49.84051036" },
    { market: "ETHUSD", asset: "ETH", quantity: "59.80861244" },
  ],
  currency: "USD", reserved: "0",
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

it("lists each forward account with its exact holdings and the cash held back for a resting buy", async () => {
  answers({ generation: 4, arms: 0, markets: [], forward: [GRID, BASKET] });
  const banner = await openReceipts();
  const list = within(banner).getByRole("list", { name: "Forward paper accounts" });
  expect(within(list).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "grid · kraken · SUIUSD · running · holds 4.00000000 SUI · 40.00000000 USD held back for a resting buy",
    "basket · kraken · BTCUSD, ETHUSD · close requested · holds 49.84051036 BTC, 59.80861244 ETH",
  ]);
  expect(within(banner).getByText(/^These hold something now/).textContent).toBe(
    "These hold something now or hold cash back for a resting buy. A freeze stops their new buys, so a " +
    "resting buy cannot fill while it lasts. It does not close what they hold: their sales, stops and exits " +
    "continue on each bar you send, and a close still sells their holdings from the next bar.",
  );
  expect(within(banner).getByText(/^0 paper arms still registered\./)).toBeDefined();
});

it("shows another kind of account, its status and an account that only holds cash back as they are", async () => {
  answers({ generation: 4, arms: 1, markets: [], forward: [{
    kind: "margin", venue: "binance", markets: ["BTCUSDT"], status: "liquidating",
    holdings: [], currency: "USDT", reserved: "12.5",
  }] });
  const banner = await openReceipts();
  const list = within(banner).getByRole("list", { name: "Forward paper accounts" });
  expect(within(list).getByRole("listitem").textContent).toBe(
    "margin · binance · BTCUSDT · liquidating · holds nothing · 12.5 USDT held back for a resting buy",
  );
});

it.each([
  ["forward accounts that are no list", {}],
  ["a forward row that is missing", [null]],
  ["an account without a kind", [{ ...GRID, kind: "" }]],
  ["an account without markets", [{ ...GRID, markets: [] }]],
  ["a market that is no name", [{ ...GRID, markets: [7] }]],
  ["holdings that are no list", [{ ...GRID, holdings: {} }]],
  ["a holding without an asset", [{ ...GRID, holdings: [{ market: "SUIUSD", quantity: "4" }] }]],
  ["a quantity that is a number", [{ ...GRID, holdings: [{ market: "SUIUSD", asset: "SUI", quantity: 4 }] }]],
  ["a negative quantity", [{ ...GRID, holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "-4" }] }]],
  ["a quantity in exponent form", [{ ...GRID, holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "4E+1" }] }]],
  ["held-back cash that is a number", [{ ...GRID, reserved: 40 }]],
  ["an account without a status", [{ ...GRID, status: undefined }]],
  ["an account without a venue", [{ ...GRID, venue: undefined }]],
  ["a holding without a market", [{ ...GRID, holdings: [{ asset: "SUI", quantity: "4" }] }]],
  ["a quantity with a leading zero", [{ ...GRID, holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "04" }] }]],
  ["a quantity that ends in a point", [{ ...GRID, holdings: [{ market: "SUIUSD", asset: "SUI", quantity: "4." }] }]],
  ["an account without a currency", [{ ...GRID, currency: "" }]],
])("shows %s as unavailable, never a shorter list", async (_case, forward) => {
  answers({ generation: 4, arms: 1, markets: [{ venue: "kraken", market: "SUIUSD", buy_fills: 2 }], forward });
  const banner = await openReceipts();
  expect(within(banner).getByText(UNAVAILABLE)).toBeDefined();
  expect(within(banner).getByText("A forward paper account file that cannot be read also causes this.")).toBeDefined();
  expect(within(banner).queryAllByRole("listitem")).toEqual([]);
});
