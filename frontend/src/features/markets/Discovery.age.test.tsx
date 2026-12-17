import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function Harness() {
  return <DiscoveryFeed discovery={useDiscovery()} url={() => "#market"} />;
}

const now = 1_796_256_016_000;
const trial = { provider: "kalshi", market_id: "KX-0", evidence_sha256: "a".repeat(64) };
const row = {
  ...trial, title: "Moved contract", matches: ["new"], reason: null, trial,
  at_ms: now - 1000, market_observed_ms: now - 51000, book_ms: now - 1000,
  open_ms: now - 66000, close_ms: now + 90000, from_ms: now - 16000,
  midpoint: "0.29", change_points: "-16",
};

function read(overrides: Record<string, unknown> = {}) {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "performance"] });
  const fetch = vi.fn(async () => Response.json({
    version: 1, now_ms: now, items: [{ ...row, ...overrides }],
  }));
  vi.stubGlobal("fetch", fetch);
  render(<Harness />);
  fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" }));
  return fetch;
}

it("expires the trial as soon as market terms age past 60 seconds with a fresh book", async () => {
  const fetch = read();
  const action = await screen.findByRole("button", { name: "Try on paper" });
  act(() => { vi.advanceTimersByTime(9000); });
  expect(action.hasAttribute("disabled")).toBe(false);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(action.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
  fireEvent.click(action);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("ages a new contract match even when no depth was recorded", async () => {
  read({ book_ms: null, trial: null, reason: "depth_unknown", midpoint: null, change_points: null, from_ms: null });
  await screen.findByText(/Opened in the past/);
  expect(screen.queryByText(/Snapshot expired/)).toBeNull();
  act(() => { vi.advanceTimersByTime(10000); });
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
});

it("blocks a stale submission between display updates", async () => {
  const fetch = read();
  const action = await screen.findByRole("button", { name: "Try on paper" });
  act(() => { vi.advanceTimersByTime(9001); });
  fireEvent.click(action);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
});

it.each([null, now, "unknown"])("rejects an invalid market observation time %s", async market_observed_ms => {
  read({ market_observed_ms });
  await screen.findByText(/Discovery unavailable/);
  expect(screen.queryByRole("button", { name: "Try on paper" })).toBeNull();
});

it("does not revive an expired snapshot after a wall clock correction", async () => {
  read();
  const action = await screen.findByRole("button", { name: "Try on paper" });
  const start = Date.now();
  vi.setSystemTime(start + 15000);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(action.hasAttribute("disabled")).toBe(true);
  vi.setSystemTime(start);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(action.hasAttribute("disabled")).toBe(true);
});
