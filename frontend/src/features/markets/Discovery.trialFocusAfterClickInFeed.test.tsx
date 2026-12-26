import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// Shapes copied from the workstation's own replies (docs/discovery.md), as in Discovery.trialFocus.test.tsx.
const NOW = 1_796_256_016_000;
const PIN = { provider: "kalshi", market_id: "KX-0", sequence: 2, evidence_sha256: "4b".repeat(32) };
const MOVER = {
  provider: "kalshi", market_id: "KX-0", title: "42 degrees or higher", matches: ["mover"],
  reason: null, midpoint: "0.29", bid: "0.28", ask: "0.3", change_points: "-12", trial: PIN,
  at_ms: NOW - 1000, book_ms: NOW - 1000, from_ms: NOW - 16000, from_bid: "0.4", from_ask: "0.5",
  open_ms: NOW - 17000, close_ms: NOW + 3_584_000, source: "Fixture",
};
const event = (at_ms: number, status: string, reason: string) => ({ at_ms, status, reason, pack_revision: "8".repeat(64) });
const REPLAY = {
  version: 1,
  strategy: { source: "Discovery neutral scenario v1", capital: "10", quantity: "5", minimum_edge: "0.02",
    probability_yes: "0.5", as_of_ms: NOW - 16000, expires_at_ms: NOW + 3_584_000 },
  report: { label: "Replay of recorded data", source: "Fixture", provider: "kalshi", market_id: "KX-0",
    sha256: PIN.evidence_sha256, observation_count: 2, first_ms: NOW - 16000, last_ms: NOW - 1000,
    gaps_over_60s: 0, pending_at_end: true,
    events: [event(NOW - 16000, "no_trade", "no_affordable_positive_edge"), event(NOW - 1000, "waiting", "awaiting_post_intent_book")],
    account: { owner: "strategy:offline-replay", cash: "10", fees: "0", realized_pnl: "0", positions: [] },
    evidence: { ordered_decisions_sha256: "d".repeat(64) } },
};

/** What a browser does on a click: focus the nearest focusable ancestor of what was clicked, else leave the page body focused. */
function clickText(node: HTMLElement) {
  fireEvent.mouseDown(node);
  const focusable = node.closest<HTMLElement>("[tabindex], button, a[href], input, select, textarea");
  if (focusable) focusable.focus();
  else (document.activeElement as HTMLElement | null)?.blur();
  fireEvent.click(node);
}

it("still focuses a trial's result after a click on the feed's own text while it replays", async () => {
  let reply!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn((url: string) => url.endsWith("/trial")
    ? new Promise<Response>(resolve => { reply = resolve; })
    : url.startsWith("/api/v1/prediction-discovery")
      ? Promise.resolve(Response.json({ version: 1, now_ms: NOW, items: [MOVER] }))
      : Promise.resolve(Response.json({ origin: "Fixture", observed_at_ms: NOW, stale: false, markets: [], next_cursor: null }))));
  render(<MarketsView />);
  const feed = within(screen.getByRole("region", { name: "Discovery feed" }));
  fireEvent.click(feed.getByRole("button", { name: "Read watchlist feed" }));
  const trial = await feed.findByRole("button", { name: "Try on paper" });
  trial.focus();
  fireEvent.click(trial);
  await feed.findByRole("button", { name: "Replaying…" });
  clickText(feed.getByText(/No run is armed\./));
  await act(async () => { reply(Response.json(REPLAY)); });
  const result = await feed.findByRole("heading", { name: "Isolated replay · 2 observations" });
  expect(document.activeElement).toBe(result);
});
