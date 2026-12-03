import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";
import { marketPath } from "./client";

const meta = { origin: "Fixture", observed_at_ms: 1730000000000, stale: false };
const market = { provider: "kalshi", market_id: "WEATHER-70", title: "Will the temperature exceed 70°F?", status: "open", close_time: null };
const level = (price: string, quantity: string) => ({ price, quantity });
const book = { ...meta, yes_bids: [level("0.31", "5")], yes_asks: [level("0.47", "9"), level("0.48", "10")], no_bids: [], no_asks: [] };
function response(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status }); }

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it("loads a bounded provider page and keeps search within the loaded results", async () => {
  const fetch = vi.fn(async (path: string) => response(path.includes("cursor=")
    ? { ...meta, markets: [], next_cursor: null }
    : { ...meta, markets: [market], next_cursor: "a+b/c" }));
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  expect(await screen.findByRole("link", { name: market.title })).toBeDefined();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "not here" } });
  expect(await screen.findByText("No contracts on this page match your search.")).toBeDefined();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Next page"));
  expect(await screen.findByText("No contracts on this page.")).toBeDefined();
  expect(fetch.mock.calls[1][0]).toBe(marketPath("kalshi", undefined, false, "a+b/c"));
  fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "WEATHER" } });
  expect(await screen.findByRole("link", { name: market.title })).toBeDefined();
});

it("ignores a late Kalshi response after switching to Polymarket", async () => {
  let finish!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn((path: string) => path.includes("polymarket")
    ? Promise.resolve(response({ ...meta, markets: [], next_cursor: null }))
    : new Promise<Response>(resolve => { finish = resolve; })));
  render(<MarketsView />);
  fireEvent.change(screen.getByLabelText("Provider"), { target: { value: "polymarket" } });
  expect(await screen.findByText("No contracts on this page.")).toBeDefined();
  finish(response({ ...meta, markets: [market], next_cursor: null }));
  await waitFor(() => expect(screen.queryByRole("link", { name: market.title })).toBeNull());
  expect(window.location.search).toContain("provider=polymarket");
});

it("restores the linked provider and contract, renders literal rules and keeps asks and bids separate", async () => {
  const title = "<i>Fixture contract</i>";
  const rule = "<img src=x>Settle when confirmed.";
  window.history.replaceState({}, "", "/?view=markets&provider=polymarket&market=id%3A1");
  const fetch = vi.fn(async (path: string) => response(path.includes("/book?")
    ? { ...book, stale: true }
    : { ...meta, ...market, title, rules: rule }));
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  expect(await screen.findByRole("heading", { name: title })).toBeDefined();
  const buy = screen.getByRole("row", { name: /Buy YES/ });
  expect(within(buy).getByText("0.47")).toBeDefined();
  expect(within(buy).getByText("9")).toBeDefined();
  expect(within(screen.getByRole("row", { name: /Sell YES/ })).getByText("0.31")).toBeDefined();
  expect(within(screen.getByRole("row", { name: /Buy NO/ })).getByText("No quote")).toBeDefined();
  expect(screen.getByText(/Stale snapshot/)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: /Resolution rules/ }));
  expect(screen.getByText(rule)).toBeDefined();
  expect(document.querySelector("img")).toBeNull();
  expect(fetch.mock.calls.map(call => call[0])).toContain(marketPath("polymarket", "id:1", true));
});

it("can retry an unavailable order book while contract rules remain readable", async () => {
  let down = true;
  window.history.replaceState({}, "", "/?view=markets&market=WEATHER-70");
  vi.stubGlobal("fetch", vi.fn(async (path: string) => path.includes("/book?")
    ? response(book, down ? 503 : 200)
    : response({ ...meta, ...market, rules: "Measured at noon." })));
  render(<MarketsView />);
  expect(await screen.findByRole("alert")).toBeDefined();
  expect(screen.getByRole("heading", { name: market.title })).toBeDefined();
  down = false;
  fireEvent.click(screen.getByText("Refresh market"));
  expect(await screen.findByRole("row", { name: /Buy YES/ })).toBeDefined();
});
