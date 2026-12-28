import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CompareMarkets } from "./CompareMarkets";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function compare(bookId: string, venue = "polymarket") {
  const origin = "Public";
  const meta = { origin, observed_at_ms: Date.now(), stale: false };
  const detail = { ...meta, provider: "kalshi" as const, market_id: "RAIN", title: "Rain tomorrow?",
    close_time: new Date(Date.now() + 86400000).toISOString(), status: "open", rules: "Airport rainfall" };
  const book = { ...meta, provider: "kalshi" as const, market_id: "RAIN", yes_bids: [], no_bids: [],
    yes_asks: [{ price: "0.42", quantity: "2" }], no_asks: [{ price: "0.60", quantity: "1" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("/book?")
    ? { ...book, market_id: bookId, provider: venue, no_asks: [{ price: "0.55", quantity: "3" }] }
    : { ...detail, provider: "polymarket", market_id: "123", title: "Snow this week?",
        rules: "Downtown snowfall", close_time: new Date(Date.now() + 604800000).toISOString() })));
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
