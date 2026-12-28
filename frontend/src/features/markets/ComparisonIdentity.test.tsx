import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CompareMarkets } from "./CompareMarkets";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); vi.restoreAllMocks(); });

async function compare(bookId: string, venue = "polymarket", options: {
  close?: number;
  opens?: number;
  tokens?: [string, string];
} = {}) {
  const origin = "Public";
  const meta = { origin, observed_at_ms: Date.now(), stale: false };
  const detail = { ...meta, provider: "kalshi" as const, market_id: "RAIN", title: "Rain tomorrow?",
    close_time: new Date(Date.now() + (options.close ?? 86400000)).toISOString(), status: "open", rules: "Airport rainfall" };
  const book = { ...meta, provider: "kalshi" as const, market_id: "RAIN", yes_bids: [], no_bids: [],
    yes_asks: [{ price: "0.42", quantity: "2" }], no_asks: [{ price: "0.60", quantity: "1" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("/book?")
    ? { ...book, market_id: bookId, provider: venue, yes_asset_id: options.tokens?.[1], no_asks: [{ price: "0.55", quantity: "3" }] }
    : { ...detail, provider: "polymarket", market_id: "123", title: "Snow this week?",
        rules: "Downtown snowfall", yes_asset_id: options.tokens?.[0],
        open_time: options.opens === undefined ? undefined : new Date(Date.now() + options.opens).toISOString(), close_time: new Date(Date.now() + 604800000).toISOString() })));
  render(<CompareMarkets provider="kalshi" revision={0} refresh={vi.fn()} detail={detail} book={book} />);
  fireEvent.click(screen.getByText("Compare with Polymarket"));
  fireEvent.change(await screen.findByLabelText("Polymarket market ID"), { target: { value: "123" } });
  fireEvent.click(screen.getByText("Compare prices"));
}

it("keeps both settlement terms and quotes without implying a joint payout", async () => {
  await compare("123");
  expect(await screen.findByText(/Closing times differ/)).toBeDefined();
  expect(screen.getByText("Airport rainfall")).toBeDefined();
  expect(screen.getByText("Downtown snowfall")).toBeDefined();
  expect(screen.getByText(/asks total 0.97/)).toBeDefined();
  expect(screen.getByText(/Both positions can lose/)).toBeDefined();
  expect(screen.queryByText(/payout/i)).toBeNull();
});

it.each([["122", "polymarket"], ["123", "kalshi"]])("rejects an unrelated book %s on %s", async (id, provider) => {
  await compare(id, provider);
  expect((await screen.findByRole("alert")).textContent).toContain("Contract identity mismatch");
  expect(screen.queryByText(/YES ask gap/)).toBeNull();
  expect(screen.queryByText(/asks total/)).toBeNull();
});

it("refuses fresh quotes when the cached terms name a different native outcome", async () => {
  await compare("123", "polymarket", { tokens: ["41", "54"] });
  expect((await screen.findByRole("alert")).textContent).toContain("Contract identity mismatch");
  expect(screen.queryByText(/YES ask gap/)).toBeNull();
});

it("withholds arithmetic while one contract has not opened", async () => {
  await compare("123", "polymarket", { opens: 60000 });
  expect(await screen.findByText(/Gap unavailable/)).toBeDefined();
  expect(screen.queryByText(/asks total/)).toBeNull();
});

it("expires the comparison at the first close without another request or input", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  const timers = vi.spyOn(window, "setTimeout");
  await compare("123", "polymarket", { close: 10000 });
  expect(await screen.findByText(/YES ask gap/)).toBeDefined();
  const requests = vi.mocked(fetch).mock.calls.length;
  const expiry = timers.mock.calls.find(([, delay]) => delay === 10000)?.[0];
  expect(typeof expiry).toBe("function");
  vi.setSystemTime(Date.now() + 10000);
  act(() => { if (typeof expiry === "function") expiry(); });
  expect(screen.getByText(/Gap unavailable/)).toBeDefined();
  expect(screen.queryByText(/asks total/)).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(requests);
});
