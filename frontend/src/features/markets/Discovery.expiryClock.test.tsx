import { Profiler, useLayoutEffect } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";
import { Feed, NOW, answer, mount, mover, serve, tick, trialButton } from "./discoveryFake";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

const read = () => fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" }));
/** Evidence that is 51 seconds old when the server answers: nine seconds remain of its minute. */
const aging = () => answer([mover({ at_ms: NOW - 51_000, market_observed_ms: NOW - 51_000, book_ms: NOW - 51_000, from_ms: NOW - 66_000 })]);

it("counts from when the read was sent, so a slow answer uses up its window", async () => {
  serve(aging(), { delay: 9000 });
  mount();
  read();
  const button = await trialButton();
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("ages an older engine's answer, which states no limit, from when it is shown, as before", async () => {
  const { max_age_ms: _, ...older } = aging();
  // Counted from the send, this answer would already be a millisecond too old when first shown.
  serve(older, { delay: 9001 });
  mount();
  read();
  const button = await trialButton();
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(9000);
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("never shows an answer that arrives too old as available, not even in its first commit", async () => {
  serve(aging(), { delay: 9001 });
  const shown: boolean[] = [];
  render(<Profiler id="discovery" onRender={() => {
    const button = [...document.querySelectorAll("button")].find(node => node.textContent === "Try on paper");
    if (button) shown.push(!button.disabled);
  }}><Feed /></Profiler>);
  read();
  expect((await trialButton()).hasAttribute("disabled")).toBe(true);
  expect(shown.length).toBeGreaterThan(0);
  expect(shown).not.toContain(true);
});

function Blocking() {
  const discovery = useDiscovery();
  useLayoutEffect(() => {
    // The page holds the main thread for ten seconds after the button mounts, before any passive effect runs.
    if (discovery.feed) vi.advanceTimersByTime(10_000);
  }, [discovery.feed]);
  return <DiscoveryFeed discovery={discovery} url={() => "#market"} />;
}

it("keeps time while the page delays its effects", async () => {
  const calls = serve(aging());
  render(<Blocking />);
  read();
  const button = await trialButton();
  expect(button.hasAttribute("disabled")).toBe(true);
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
});

it("never reopens a trial when the computer's clock is set back", async () => {
  serve(aging());
  mount();
  read();
  const button = await trialButton();
  const start = Date.now();
  vi.setSystemTime(start + 15_000);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
  vi.setSystemTime(start);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("keeps time by the steady clock when the computer's clock is set back while a trial is on", async () => {
  serve(aging());
  mount();
  read();
  const button = await trialButton();
  vi.setSystemTime(Date.now() - 3_600_000);
  tick(10_000);
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("counts time asleep, when only the wall clock moves", async () => {
  serve(aging());
  mount();
  read();
  const button = await trialButton();
  vi.setSystemTime(Date.now() + 70_000);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("checks again at once when a hidden tab is shown, without waiting for a held-back timer", async () => {
  serve(aging());
  mount();
  read();
  const button = await trialButton();
  vi.setSystemTime(Date.now() + 70_000);
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  expect(button.hasAttribute("disabled")).toBe(true);
});

it("starts nothing from a click after expiry and before the next tick, and moves focus to the reason", async () => {
  const calls = serve(aging());
  mount();
  read();
  const button = await trialButton();
  tick(9000);
  expect(button.hasAttribute("disabled")).toBe(false);
  act(() => { vi.advanceTimersByTime(1); });
  button.focus();
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(document.activeElement).toBe(screen.getByText("Snapshot expired. Read again for current matches."));
});

const event = (at_ms: number, status: string, reason: string) => ({ at_ms, status, reason, pack_revision: "8".repeat(64) });
const replay = {
  version: 1,
  strategy: { source: "Discovery neutral scenario v1", capital: "10", quantity: "5", minimum_edge: "0.02",
    probability_yes: "0.5", as_of_ms: NOW - 16000, expires_at_ms: NOW + 3_584_000 },
  report: { label: "Replay of recorded data", source: "Fixture", provider: "kalshi", market_id: "KX-0",
    sha256: "4b".repeat(32), observation_count: 2, first_ms: NOW - 16000, last_ms: NOW - 1000, gaps_over_60s: 0,
    pending_at_end: true, events: [event(NOW - 16000, "no_trade", "no_affordable_positive_edge"),
      event(NOW - 1000, "waiting", "awaiting_post_intent_book")],
    account: { owner: "strategy:offline-replay", cash: "10", fees: "0", realized_pnl: "0", positions: [] },
    evidence: { ordered_decisions_sha256: "d".repeat(64) } },
};

it.each([
  ["refusal", () => Response.json({ code: "evidence_changed" }, { status: 409 }), "alert",
    "This evidence expired or changed. Read the feed again before another trial."],
  ["replay", () => Response.json(replay), "heading", "Isolated replay · 2 observations"],
] as const)("keeps a running trial's button and focus when its evidence expires, then focuses the workstation's %s", async (_, reply, role, text) => {
  let release!: () => void;
  const answered = new Promise<void>(resolve => { release = resolve; });
  serve(answer([mover()]), { trial: async () => { await answered; return reply(); } });
  mount();
  read();
  const button = await trialButton();
  button.focus();
  fireEvent.click(button);
  tick(60_000);
  expect(screen.getByRole("button", { name: "Replaying…" })).toBe(button);
  expect(button.hasAttribute("disabled")).toBe(false);
  expect(document.activeElement).toBe(button);
  expect(screen.queryByText(/Snapshot expired/)).toBeNull();
  release();
  const outcome = await screen.findByRole(role, { name: role === "heading" ? text : undefined });
  if (role === "alert") expect(outcome.textContent).toBe(text);
  expect(document.activeElement).toBe(outcome);
  // Once answered, the row shows its expiry beneath the answer, as before.
  const note = screen.getByText(/^Snapshot expired/);
  expect(outcome.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(document.activeElement).toBe(outcome);
});

it("shows the expiry note beneath a finished trial's result once its evidence ages, as before", async () => {
  serve(answer([mover()]), { trial: async () => Response.json(replay) });
  mount();
  read();
  const button = await trialButton();
  button.focus();
  fireEvent.click(button);
  const result = await screen.findByRole("heading", { name: "Isolated replay · 2 observations" });
  expect(document.activeElement).toBe(result);
  expect(screen.queryByText(/Snapshot expired/)).toBeNull();
  tick(60_000);
  const note = screen.getByText("Snapshot expired. Read again for current matches.");
  expect(result.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(document.activeElement).toBe(result);
});
