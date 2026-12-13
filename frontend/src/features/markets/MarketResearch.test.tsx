import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CompareMarkets } from "./CompareMarkets";
import { PriceHistory } from "./PriceHistory";
import type { Book, MarketDetail } from "./client";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const metadata = { origin: "Kalshi public data", stale: false, observed_at_ms: Date.now() };
const detail: MarketDetail = { ...metadata, provider: "kalshi", market_id: "TEST", title: "Test",
  close_time: new Date(Date.now() + 86_400_000).toISOString(), status: "open", rules: "Use hourly readings." };
const book: Book = { ...metadata, yes_bids: [], no_bids: [], yes_asks: [{ price: "0.51", quantity: "3" }],
  no_asks: [{ price: "0.54", quantity: "2" }] };

it("loads history on demand, labels partial coverage and lets the reader inspect observations", async () => {
  const fetch = vi.fn(async () => Response.json({
    provider: "kalshi", market_id: "TEST", origin: "Fixture", resource: "trades", complete: false,
    rows: [{ at_ms: 1234000, yes_price: "0.4", quantity: "1" }, { at_ms: 1254000, yes_price: "0.45", quantity: "2" }],
  }));
  vi.stubGlobal("fetch", fetch);
  render(<PriceHistory provider="kalshi" market="TEST" />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/YES price history/));
  expect(await screen.findByRole("img")).toBeDefined();
  expect(screen.getByText(/Partial history/)).toBeDefined();
  fireEvent.change(screen.getByRole("slider"), { target: { value: "0" } });
  expect(screen.getByText("YES 0.4")).toBeDefined();
  fireEvent.click(screen.getByText("7 days"));
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("pairs only by selection, refreshes both books, and suppresses the gap on a stale observation", async () => {
  const refresh = vi.fn();
  const fetch = vi.fn(async (path: string) => Response.json({
    ...(path.includes("/book?") ? { ...book, yes_asks: [{ price: "0.450001", quantity: "2" }] }
      : { ...detail, title: "Test question", rules: "Daily readings", close_time: new Date(Date.now() + 500000).toISOString() }),
    provider: "polymarket", market_id: "123", origin: "Polymarket public data",
  }));
  vi.stubGlobal("fetch", fetch);
  const props = { provider: "kalshi" as const, revision: 0, refresh, detail };
  const { rerender } = render(<CompareMarkets {...props} book={book} />);
  fireEvent.click(screen.getByText("Compare with Polymarket"));
  fireEvent.change(await screen.findByLabelText("Polymarket market ID"), { target: { value: "123" } });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Compare prices"));
  expect(refresh).toHaveBeenCalledOnce();
  expect(await screen.findByText("0.059999")).toBeDefined();
  expect(screen.getByText(/0.009999 below/)).toBeDefined();
  expect(screen.getByText(/Closing times differ/)).toBeDefined();
  rerender(<CompareMarkets {...props} book={{ ...book, stale: true }} />);
  expect(screen.queryByText("0.059999")).toBeNull();
  expect(screen.getByText(/Gap unavailable/)).toBeDefined();
});
