import { Profiler } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CompareMarkets } from "./CompareMarkets";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("has the first close timer in place when the price gap first commits", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  const timers = vi.spyOn(window, "setTimeout");
  const snapshot = { origin: "Public", observed_at_ms: Date.now(), stale: false };
  const detail = { ...snapshot, provider: "kalshi" as const, market_id: "RAIN", title: "Rain?",
    status: "open", rules: "Airport", close_time: new Date(Date.now() + 10000).toISOString() };
  const book = { ...snapshot, provider: "kalshi" as const, market_id: "RAIN", yes_bids: [], no_bids: [],
    yes_asks: [{ price: "0.42", quantity: "2" }], no_asks: [{ price: "0.60", quantity: "1" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json({
    ...(url.includes("/book?") ? book : detail), provider: "polymarket", market_id: "123",
    close_time: new Date(Date.now() + 20000).toISOString(),
  })));

  // Observe the commit itself. Waiting for the DOM can also let passive effects run.
  let armedAtFirstGap: boolean | undefined;
  render(<Profiler id="comparison" onRender={() => {
    if (armedAtFirstGap === undefined && screen.queryByText(/YES ask gap/)) {
      armedAtFirstGap = timers.mock.calls.some(([callback, delay]) => typeof callback === "function" && delay === 10000);
    }
  }}>
    <CompareMarkets provider="kalshi" revision={0} refresh={vi.fn()} detail={detail} book={book} />
  </Profiler>);
  fireEvent.click(screen.getByText("Compare with Polymarket"));
  fireEvent.change(await screen.findByLabelText("Polymarket market ID"), { target: { value: "123" } });
  fireEvent.click(screen.getByText("Compare prices"));
  expect(await screen.findByText(/YES ask gap/)).toBeDefined();
  expect(armedAtFirstGap).toBe(true);
});
