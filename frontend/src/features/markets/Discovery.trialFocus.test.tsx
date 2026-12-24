import { Profiler } from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// Shapes copied from the workstation's own replies (docs/discovery.md), as in Discovery.test.tsx.
const NOW = 1_796_256_016_000;
const PIN = { provider: "kalshi", market_id: "KX-0", sequence: 2, evidence_sha256: "4b".repeat(32) };
const MOVER = {
  provider: "kalshi", market_id: "KX-0", title: "42 degrees or higher", matches: ["mover"],
  reason: null, midpoint: "0.29", bid: "0.28", ask: "0.3", change_points: "-12", trial: PIN,
  at_ms: NOW - 1000, book_ms: NOW - 1000, from_ms: NOW - 16000, from_bid: "0.4", from_ask: "0.5",
  open_ms: NOW - 17000, close_ms: NOW + 3_584_000, source: "Fixture",
};
const event = (at_ms: number, status: string, reason: string) => ({ at_ms, status, reason, pack_revision: "8".repeat(64) });
function replay(sha256 = PIN.evidence_sha256) {
  const events = [event(NOW - 16000, "no_trade", "no_affordable_positive_edge"), event(NOW - 1000, "waiting", "awaiting_post_intent_book")];
  return {
    version: 1,
    strategy: { source: "Discovery neutral scenario v1", capital: "10", quantity: "5", minimum_edge: "0.02",
      probability_yes: "0.5", as_of_ms: NOW - 16000, expires_at_ms: NOW + 3_584_000 },
    report: { label: "Replay of recorded data", source: "Fixture", provider: "kalshi", market_id: "KX-0",
      sha256, observation_count: events.length, first_ms: NOW - 16000, last_ms: NOW - 1000,
      gaps_over_60s: 0, pending_at_end: true, events,
      account: { owner: "strategy:offline-replay", cash: "10", fees: "0", realized_pnl: "0", positions: [] },
      evidence: { ordered_decisions_sha256: "d".repeat(64) } },
  };
}

function Feed() {
  const discovery = useDiscovery();
  return <DiscoveryFeed discovery={discovery} url={() => "#"} />;
}

/** A browser may paint any commit, so focus must already be on the outcome in the commit that first shows it. */
it.each([
  ["finished", replay(), "h3", /^Isolated replay · 2 observations$/],
  ["refused", replay("c".repeat(64)), "[role=alert]", /^Trial unavailable\. The reply did not match/],
])("moves focus to a %s trial in the same commit that shows it", async (_, reply, selector, text) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.endsWith("/trial")
    ? reply : { version: 1, now_ms: NOW, items: [MOVER] })));
  const commits: { shown: boolean; focused: boolean }[] = [];
  render(<Profiler id="discovery" onRender={() => {
    const outcome = [...document.querySelectorAll(selector)].find(node => text.test(node.textContent ?? ""));
    commits.push({ shown: outcome !== undefined, focused: outcome !== undefined && document.activeElement === outcome });
  }}><Feed /></Profiler>);
  fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" }));
  const feedPanel = within(screen.getByRole("region", { name: "Discovery feed" }));
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  button.focus();
  fireEvent.click(button);
  await feedPanel.findByText(text);
  expect(commits.find(commit => commit.shown)).toEqual({ shown: true, focused: true });
});
