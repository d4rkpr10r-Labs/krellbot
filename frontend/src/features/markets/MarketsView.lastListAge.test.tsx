import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

const NOW = Date.UTC(2026, 11, 4, 14, 0, 0);
const market = { provider: "kalshi", market_id: "WEATHER-70", title: "Will the temperature exceed 70°F?", status: "open", close_time: null };
const lifetime = 60_000;

/** The list route's payload: the server reports the age of the list it served. */
function list(age_ms: number) {
  return {
    origin: "Kalshi public data", observed_at_ms: NOW - age_ms, age_ms, stale_after_ms: lifetime,
    stale: age_ms > lifetime, markets: [market], next_cursor: null,
  };
}

function serve(body: unknown, status = 200) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));
}

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it("shows the last list a busy provider left, marked with its age", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  serve(list(4 * 60_000));
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByRole("link", { name: market.title })).toBeDefined();
  const source = screen.getByText(/Stale snapshot/);
  expect(source.textContent).toMatch(/^Kalshi public data · Stale snapshot · .+ · 4 min old$/);
  await act(async () => { await vi.advanceTimersByTimeAsync(2 * 60_000); });
  expect(source.textContent).toMatch(/· 6 min old$/);
});

it("leaves a fresh list unmarked until it ages past the fresh window, then marks it without reading it again", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  const fetch = vi.fn(async () => new Response(JSON.stringify(list(0))));
  vi.stubGlobal("fetch", fetch);
  await act(async () => { render(<MarketsView />); });
  const source = screen.getByText(/Snapshot/);
  expect(source.textContent).not.toMatch(/old/);
  await act(async () => { await vi.advanceTimersByTimeAsync(lifetime + 1); });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(source.textContent).toMatch(/Stale snapshot · .+ · 1 min old$/);
  expect(screen.getByRole("link", { name: market.title })).toBeDefined();
});

it("marks a busy provider's young last list with its age", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  serve({ ...list(20_000), provider_busy: true });
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByText(/Snapshot/).textContent).toMatch(/^Kalshi public data · Snapshot · .+ · 20 s old$/);
});

it("shows today's plain message when a busy provider left no earlier list", async () => {
  serve({ error: { code: "prediction_rate_limited", message: "The provider is busy. Try again shortly." } }, 429);
  render(<MarketsView />);
  expect((await screen.findByRole("alert")).textContent)
    .toBe("The provider is receiving too many requests. Try again shortly.");
  expect(screen.queryByRole("link", { name: market.title })).toBeNull();
});
