import { act, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";

// Shapes copied from the workstation's own replies (docs/discovery.md), as in Discovery.test.tsx.
export const NOW = 1_796_256_016_000;
export const PIN = { provider: "kalshi", market_id: "KX-0", sequence: 2, evidence_sha256: "4b".repeat(32) };
type Row = Record<string, unknown>;
/** A mover whose market record, capture and book were all read a second before the server answered. */
export const mover = (extra: Row = {}): Row => ({
  provider: "kalshi", market_id: "KX-0", title: "42 degrees or higher", matches: ["mover"],
  reason: null, midpoint: "0.29", bid: "0.28", ask: "0.3", change_points: "-12", trial: PIN,
  at_ms: NOW - 1000, market_observed_ms: NOW - 1000, book_ms: NOW - 1000, from_ms: NOW - 16000,
  from_bid: "0.4", from_ask: "0.5", open_ms: NOW - 17000, close_ms: NOW + 3_584_000, source: "Fixture", ...extra,
});
export const answer = (items: Row[], extra: Row = {}) => ({ version: 1, now_ms: NOW, max_age_ms: 60_000, items, ...extra });

/**
 * The feed with a fake workstation and fake clocks. Timers fire only when a test moves time on;
 * `delay` is how long the feed answer takes. Returns every discovery request made.
 */
export function serve(feed: unknown, { delay = 0, trial }: { delay?: number; trial?: () => Promise<Response> } = {}) {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "performance"] });
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url.endsWith("/trial") && trial) return trial();
    vi.advanceTimersByTime(delay);
    return Response.json(feed);
  }));
  return calls;
}

export function Feed() {
  return createElement(DiscoveryFeed, { discovery: useDiscovery(), url: () => "#market" });
}

export function mount() { render(createElement(Feed)); }

export const tick = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
export const trialButton = () => screen.findByRole("button", { name: "Try on paper" });
