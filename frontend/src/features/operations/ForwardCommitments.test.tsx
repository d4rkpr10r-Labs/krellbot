import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

afterEach(() => {cleanup(); vi.unstubAllGlobals();});

async function open(forward: unknown) {
  const get = vi.fn()
    .mockResolvedValueOnce(Response.json({ generation: 4, engaged: true }))
    .mockResolvedValueOnce(Response.json({ generation: 4, arms: 1, markets: [], forward }));
  vi.stubGlobal("fetch", get);
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>);
  const disclosure = (await screen.findByLabelText("Entry freeze")).querySelector("details")!;
  disclosure.open = true;
  fireEvent(disclosure, new Event("toggle"));
}

it("keeps short entries and withdrawn quote bids separate from buy fills", async () => {
  await open([
    {kind:"margin", venue:"binance", markets:["BTCUSDT"], direction:"short", state:"closed", entry_fills:1},
    {kind:"maker", venue:"coinbase", markets:["BTC-USD"], direction:"long", state:"closing", entry_fills:3},
  ]);
  expect((await screen.findByText(/binance · BTCUSDT/)).textContent).toContain("margin · short · closed · 1 entry fill");
  expect(screen.getByText(/coinbase · BTC-USD/).textContent).toContain("maker · long · closing · 3 entry fills");
  expect(screen.getByText(/1 paper arm/)).toBeTruthy();
  expect(screen.getByText(/covering shorts/i)).toBeTruthy();
});

it("withholds a partial report when forward history has an invalid count", async () => {
  await open([{kind:"maker", venue:"coinbase", markets:["BTC-USD"], direction:"long", state:"active", entry_fills:-1}]);
  expect(await screen.findByText(/Receipts unavailable/)).toBeTruthy();
  expect(screen.queryByText(/1 paper arm/)).toBeNull();
});
