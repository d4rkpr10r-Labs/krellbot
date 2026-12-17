import { act, cleanup, fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MarketAlerts, useMarketBookAlerts, useMarketPageAlerts, useMarketWatch, usePaperRunAlerts } from "./MarketAlerts";
import { loadAlerts, type RunSummary } from "./marketAlertState";
import type { Book, MarketPage } from "./client";
import { useSnapshot } from "./useSnapshot";

const now = Date.UTC(2026, 11, 1);
const meta = { origin: "Kalshi public data", observed_at_ms: now, stale: false };
const old = { provider: "kalshi", market_id: "KX-1", title: "Old contract", status: "open",
  yes_ask: "0.29", open_time: new Date(now - 5000).toISOString(), close_time: null } as const;
const run: RunSummary = { provider: "kalshi", market_id: old.market_id, run_id: "test-1",
  last_check_ms: now, last_decision: { status: "filled", intent: "buy_yes" } };

function Feed({ page, book, runs = [] }: { page?: MarketPage; book?: Book; runs?: RunSummary[] }) {
  useMarketPageAlerts("kalshi", page ? { loading: false, value: page } : { loading: true },
    page?.markets.filter(market => market.category !== "Excluded") ?? []);
  useMarketBookAlerts("kalshi", old.market_id, book ? { loading: false, value: book } : { loading: true });
  usePaperRunAlerts({ loading: false, value: { runs } });
  const auto = useMarketWatch("runs");
  return <div>{auto ? "Watching runs" : "Manual runs"}</div>;
}
function view(props: Parameters<typeof Feed>[0]) {
  return <MarketAlerts><Feed {...props} /></MarketAlerts>;
}
function expand() { fireEvent.click(screen.getByRole("button", { name: /Market alerts/ })); }
function messages() {
  return within(screen.getByRole("list", { name: "Recent alerts" })).getAllByRole("listitem").map(li => li.textContent);
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(now);
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("measures cumulative YES ask moves exactly and ignores busy, stale, sample and out-of-order prices", () => {
  const page = { ...meta, markets: [old], next_cursor: null };
  const result = render(view({ page }));
  expand();
  fireEvent.change(screen.getByLabelText(/YES ask moves/), { target: { value: "1" } });
  result.rerender(view({ page: { ...page, provider_busy: true, observed_at_ms: now + 1, markets: [{ ...old, yes_ask: "0.80" }] } }));
  const book = (price: string, offset: number) => ({ ...meta, observed_at_ms: now + offset,
    yes_asks: [{ price, quantity: "3" }], yes_bids: [], no_asks: [], no_bids: [] });
  result.rerender(view({ book: { ...book("0.01", 2), stale: true } }));
  result.rerender(view({ book: { ...book("0.01", 3), origin: "Fixture" } }));
  result.rerender(view({ book: book("0.299", 4) }));
  result.rerender(view({ book: book("0.50", 3) }));
  expect(screen.getByText("No alerts yet.")).toBeDefined();
  result.rerender(view({ book: book("0.30", 5) }));
  result.rerender(view({ book: book("0.30", 6) }));
  expect(messages()).toEqual([expect.stringContaining("YES ask 0.29 → 0.30")]);
  result.rerender(view({ book: book("0.285", 7) }));
  expect(messages()[0]).toContain("YES ask 0.30 → 0.285");
  expect(messages()).toHaveLength(2);
});

it("only reports dated, newly opened matches, with a bounded inbox and persistent read/clear/reset", () => {
  localStorage.setItem("krellbot.markets.alerts.v1", '{"settings":null}');
  const result = render(view({}));
  expand();
  fireEvent.click(screen.getByLabelText(/New contracts/));
  const markets = Array.from({ length: 32 }, (_, i) => ({ ...old, market_id: "NEW-" + i,
    title: "Contract " + i, open_time: new Date(now + i + 1).toISOString() }));
  const page = { ...meta, observed_at_ms: now + 40, next_cursor: null,
    markets: [old, ...markets, { ...markets[0], market_id: "OTHER", category: "Excluded" },
      { ...markets[0], market_id: "UNKNOWN", open_time: null }] };
  result.rerender(view({ page }));
  expect(messages()).toHaveLength(30);
  expect(messages()[0]).toContain("NEW-31");
  expect(loadAlerts().seen).toHaveLength(32);
  fireEvent.click(screen.getByText("Mark all read"));
  result.unmount();
  render(view({ page }));
  expand();
  expect(screen.queryByText("Mark all read")).toBeNull();
  expect(messages()).toHaveLength(30);
  fireEvent.click(screen.getByText("Clear history"));
  expect(screen.getByText("No alerts yet.")).toBeDefined();
  fireEvent.click(screen.getByText("Reset alerts"));
  expect(localStorage.getItem("krellbot.markets.alerts.v1")).toBeNull();
});

it("observes new strategy events only once, with optional read-only refresh", () => {
  const result = render(view({ runs: [run] }));
  expand();
  fireEvent.click(screen.getByLabelText(/Paper strategy/));
  expect(screen.getByText("No alerts yet.")).toBeDefined();
  expect(screen.getByText("Manual runs")).toBeDefined();
  fireEvent.click(screen.getByLabelText(/Refresh every minute/));
  expect(screen.getByText("Watching runs")).toBeDefined();
  const filled = { ...run, last_check_ms: now + 100 };
  result.rerender(view({ runs: [filled] }));
  result.rerender(view({ runs: [filled] }));
  expect(messages()).toEqual([expect.stringContaining("Paper run test-1 · buy yes filled")]);
  const settled = { ...filled, last_check_ms: now + 200, last_decision: { status: "settled" } };
  result.rerender(view({ runs: [settled] }));
  result.rerender(view({ runs: [{ ...settled, last_check_ms: now + 300 }] }));
  expect(messages()).toHaveLength(2);
  expect(messages()[0]).toContain("settled");
  fireEvent.click(screen.getByLabelText(/Paper strategy/));
  expect(screen.getByText("Manual runs")).toBeDefined();
});

async function wait(ms: number) { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); }

it("resumes a visible watch after temporary feed failure and stops at a denied session", async () => {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  const fetch = vi.fn(async () => new Response(null, { status: 403 }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(new Response(JSON.stringify(meta)));
  vi.stubGlobal("fetch", fetch);
  const reader = renderHook(() => useSnapshot("test", 0, false, true));
  await wait(1);
  expect(reader.result.current).toHaveProperty("error");
  await wait(60_000);
  expect(reader.result.current).toEqual({ loading: false, value: meta });
  await wait(180_000);
  expect(reader.result.current).toHaveProperty("error", "Reconnect to the workstation and try again.");
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("reuses the current reader, defers to busy retries and suspends watches when hidden, off or on fixtures", async () => {
  const visible = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  const fetch = vi.fn(async () => new Response(JSON.stringify(meta)));
  vi.stubGlobal("fetch", fetch);
  const reader = renderHook(({ watch }) => useSnapshot("test", 0, true, watch), { initialProps: { watch: false } });
  await wait(60_000);
  reader.rerender({ watch: true });
  await wait(59_999);
  expect(fetch).toHaveBeenCalledTimes(1);
  visible.mockReturnValue("hidden");
  await wait(1);
  expect(fetch).toHaveBeenCalledTimes(1);
  visible.mockReturnValue("visible");
  fetch.mockImplementation(async () => new Response(JSON.stringify({ ...meta, provider_busy: true })));
  await wait(120_000);
  // Initial + 1 scheduled read + 4 busy retries (one, not two, at the next minute).
  expect(fetch).toHaveBeenCalledTimes(6);
  fetch.mockImplementation(async () => new Response(JSON.stringify({ ...meta, origin: "Fixture" })));
  await wait(180_000);
  expect(fetch).toHaveBeenCalledTimes(7);
  reader.unmount();
  await wait(60_000);
  expect(fetch).toHaveBeenCalledTimes(7);
});

it("does not overlap background requests or drop the last snapshot while waiting", async () => {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  const fetch = vi.fn(async () => new Response(JSON.stringify(meta)));
  vi.stubGlobal("fetch", fetch);
  const reader = renderHook(({ watch }) => useSnapshot("test", 0, false, watch), { initialProps: { watch: true } });
  await wait(1);
  let finish!: (r: Response) => void;
  fetch.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await wait(180_000);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(reader.result.current).toEqual({ loading: false, value: meta });
  reader.rerender({ watch: false });
  finish(new Response(JSON.stringify(meta)));
  await wait(120_000);
  expect(fetch).toHaveBeenCalledTimes(2);
});
