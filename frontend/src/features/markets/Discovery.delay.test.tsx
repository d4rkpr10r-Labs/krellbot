import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useLayoutEffect } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function Harness({ blockCommit }: { blockCommit: boolean }) {
  const discovery = useDiscovery();
  useLayoutEffect(() => {
    // Simulate the parent occupying the main thread after the button mounts,
    // before React dispatches any passive effects.
    if (blockCommit && discovery.feed) vi.advanceTimersByTime(10000);
  }, [blockCommit, discovery.feed]);
  return <DiscoveryFeed discovery={discovery} url={() => "#market"} />;
}

async function read(delay: number, blockCommit = false) {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "performance"] });
  const now = 1_796_256_016_000;
  const trial = { provider: "kalshi", market_id: "KX-0", evidence_sha256: "d".repeat(64) };
  const fetch = vi.fn(async () => {
    const response = Response.json({ version: 1, now_ms: now, items: [{
      ...trial, title: "Contract", matches: ["new"], trial, reason: null,
      at_ms: now - 1000, market_observed_ms: now - 51000, book_ms: now - 1000,
      open_ms: now - 66000, close_ms: now + 90000, from_ms: now - 16000,
      midpoint: "0.29", change_points: "-16",
    }] });
    vi.advanceTimersByTime(delay);
    return response;
  });
  vi.stubGlobal("fetch", fetch);
  render(<Harness blockCommit={blockCommit} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" })); });
  return { fetch, action: screen.getByRole("button", { name: "Try on paper" }) };
}

it("counts time from dispatch while the feed response is delayed", async () => {
  const { fetch, action } = await read(9000);
  expect(action.hasAttribute("disabled")).toBe(false);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(action.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
  fireEvent.click(action);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("disables an already expired response before the first timer tick", async () => {
  const { action } = await read(9001);
  expect(action.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
});

it("keeps aging when the parent delays passive effect dispatch", async () => {
  const { fetch, action } = await read(0, true);
  expect(action.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
  fireEvent.click(action);
  expect(fetch).toHaveBeenCalledTimes(1);
});
