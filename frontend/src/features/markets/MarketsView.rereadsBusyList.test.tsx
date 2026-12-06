import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";
import { REREAD_MS } from "./useSnapshot";

const NOW = Date.UTC(2026, 11, 4, 14, 0, 0);
const lifetime = 60_000;
const market = { provider: "kalshi", market_id: "WEATHER-70", title: "Will the temperature exceed 70°F?", status: "open", close_time: null };
const busy = { error: { code: "prediction_rate_limited", message: "The provider is busy. Try again shortly." } };
const busyMessage = "The provider is receiving too many requests. Try again shortly.";

/**
 * The list route's payload, read `age_ms` before `at`: the server calls it stale past the fresh window.
 * `busy`: the server answered with the last list a busy provider left (`provider_busy`).
 */
function list(age_ms: number, at = NOW, busy = false) {
  return {
    origin: "Kalshi public data", observed_at_ms: at - age_ms, age_ms, stale_after_ms: lifetime,
    stale: age_ms > lifetime, markets: [market], next_cursor: null, provider_busy: busy,
  };
}

/** Answers each read with the next reply, repeating the last one. */
function serve(...replies: [body: unknown, status?: number][]) {
  const fetch = vi.fn(async (_path: string) => {
    const [body, status = 200] = replies.length > 1 ? replies.shift()! : replies[0];
    return new Response(JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function wait(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it("reads a busy provider's last list again every 15 s, updates its age line, and stops once the provider answers", async () => {
  const healthy = list(0, NOW + 2 * REREAD_MS);
  const fetch = serve([list(4 * 60_000, NOW, true)], [list(4 * 60_000, NOW + REREAD_MS, true)], [healthy]);
  await act(async () => { render(<MarketsView />); });
  const source = screen.getByText(/Stale snapshot/);
  expect(source.textContent).toMatch(/· 4 min old$/);

  await wait(REREAD_MS - 1);
  expect(fetch).toHaveBeenCalledTimes(1);
  await wait(1);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[0][0]);
  expect(source.textContent).toMatch(/Stale snapshot/);

  await wait(REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(fetch.mock.calls[2][0]).toBe(fetch.mock.calls[0][0]);
  expect(source.textContent).toMatch(/^Kalshi public data · Snapshot · /);
  expect(source.textContent).not.toMatch(/old/);
  expect(source.querySelector("time")?.getAttribute("dateTime")).toBe(new Date(healthy.observed_at_ms).toISOString());
  expect(screen.getByRole("link", { name: market.title })).toBeDefined();

  // No polling after recovery: the healthy list ages past its fresh window and is only marked stale.
  await wait(10 * 60_000);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(source.textContent).toMatch(/^Kalshi public data · Stale snapshot · /);
});

it("reads a busy provider's young last list again within 15 s, and not again once the provider answers", async () => {
  // The provider answered 429 with a short Retry-After, and the server served a list it read 20 s earlier.
  const young = list(20_000, NOW, true);
  const healthy = list(0, NOW + REREAD_MS);
  const fetch = serve([young], [healthy]);
  await act(async () => { render(<MarketsView />); });
  const source = screen.getByText(/Snapshot/);
  expect(source.textContent).toMatch(/^Kalshi public data · Snapshot · .+ · 20 s old$/);

  await wait(REREAD_MS - 1);
  expect(fetch).toHaveBeenCalledTimes(1);
  await wait(1);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[0][0]);
  expect(source.textContent).toMatch(/^Kalshi public data · Snapshot · /);
  expect(source.textContent).not.toMatch(/old/);
  expect(source.querySelector("time")?.getAttribute("dateTime")).toBe(new Date(healthy.observed_at_ms).toISOString());

  await wait(10 * 60_000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("never reads a list again for its age alone", async () => {
  // A stale list the provider itself served: the server did not flag the provider busy.
  const fetch = serve([list(4 * 60_000)], [list(0, NOW)]);
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByText(/Stale snapshot/)).toBeDefined();
  await wait(10 * 60_000);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("stops reading again when the view unmounts", async () => {
  const fetch = serve([list(4 * 60_000, NOW, true)]);
  let view!: ReturnType<typeof render>;
  await act(async () => { view = render(<MarketsView />); });
  view.unmount();
  await wait(3 * REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("runs one timer: Refresh list replaces the pending re-read", async () => {
  const fetch = serve([list(20_000, NOW, true)]);
  await act(async () => { render(<MarketsView />); });
  await wait(10_000);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Refresh list" })); });
  expect(fetch).toHaveBeenCalledTimes(2);
  await wait(REREAD_MS - 10_000);
  expect(fetch).toHaveBeenCalledTimes(2);
  await wait(10_000);
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("stops the old provider's re-reads when the person changes provider", async () => {
  const fetch = vi.fn(async (path: string) => new Response(JSON.stringify(
    path.includes("provider=polymarket") ? { ...list(0), origin: "Polymarket public data", markets: [] } : list(4 * 60_000, NOW, true))));
  vi.stubGlobal("fetch", fetch);
  await act(async () => { render(<MarketsView />); });
  await act(async () => { fireEvent.change(screen.getByLabelText("Provider"), { target: { value: "polymarket" } }); });
  expect(fetch).toHaveBeenCalledTimes(2);
  await wait(3 * REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("keeps today's message for a 429 with no earlier list, and reads again every 15 s until a list comes back", async () => {
  const fetch = serve([busy, 429], [busy, 429], [list(0, NOW + 2 * REREAD_MS)]);
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByRole("alert").textContent).toBe(busyMessage);

  await wait(REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert").textContent).toBe(busyMessage);

  await wait(REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(screen.getByRole("link", { name: market.title })).toBeDefined();
  expect(screen.queryByRole("alert")).toBeNull();

  await wait(REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("does not read again after other failures", async () => {
  const fetch = serve([{}, 503]);
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByRole("alert").textContent).toBe("The data source is unavailable. Try again shortly.");
  await wait(3 * REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("keeps a failed re-read's message once the earlier list's fresh window ends", async () => {
  // The earlier list is 20 s old with a 60 s window, so it would turn stale 40 s after it arrived.
  const fetch = serve([list(20_000, NOW, true)], [{}, 503]);
  await act(async () => { render(<MarketsView />); });
  expect(screen.getByText(/Snapshot/).textContent).toMatch(/· 20 s old$/);

  await wait(REREAD_MS);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert").textContent).toBe("The data source is unavailable. Try again shortly.");

  await wait(lifetime);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert").textContent).toBe("The data source is unavailable. Try again shortly.");
  expect(screen.queryByRole("link", { name: market.title })).toBeNull();
});
