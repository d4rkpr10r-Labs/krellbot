import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NOW, answer, mount, mover, serve, tick, trialButton } from "./discoveryFake";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

const read = () => fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" }));
const UNREADABLE = "Discovery unavailable. The reply did not match the request. Read the feed again.";

it("turns the trial off once the market record is older than the stated limit, though the book is fresh", async () => {
  const calls = serve(answer([mover({ market_observed_ms: NOW - 51_000 })]));
  mount();
  read();
  const button = await trialButton();
  tick(9000);
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText("The market record is over 60 seconds old.")).toBeDefined();
  const note = screen.getByText("Snapshot expired. Read again for current matches.");
  // Below the button, so turning off does not move it.
  expect(button.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
});

it("ages the evidence against the limit the workstation states, not a fixed minute", async () => {
  serve(answer([mover()], { max_age_ms: 30_000 }));
  mount();
  read();
  const button = await trialButton();
  tick(29_000);
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText("The book is over 30 seconds old.")).toBeDefined();
});

it("says the contract has closed when its cutoff comes first", async () => {
  serve(answer([mover({ close_ms: NOW + 5000 })]));
  mount();
  read();
  const button = await trialButton();
  tick(4000);
  expect(button.hasAttribute("disabled")).toBe(false);
  tick(1000);
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText("The contract has closed.")).toBeDefined();
});

it("ages a new contract's match when no book was recorded", async () => {
  serve(answer([mover({
    market_observed_ms: NOW - 51_000, matches: ["new"], reason: "depth_unknown", trial: null, book_ms: null,
    midpoint: null, bid: null, ask: null, change_points: null, from_ms: null, from_bid: null, from_ask: null,
  })]));
  mount();
  read();
  await screen.findByText(/Opened in the past 24 hours/);
  expect(screen.queryByText(/Snapshot expired/)).toBeNull();
  tick(10_000);
  expect(screen.getByText("The market record is over 60 seconds old.")).toBeDefined();
  expect(screen.getByText(/^Snapshot expired/)).toBeDefined();
});

it.each([
  ["a trial without its market record time", mover({ market_observed_ms: null })],
  ["a market record read after its capture", mover({ market_observed_ms: NOW })],
  ["a market record time that is not a time", mover({ market_observed_ms: "unknown" })],
  ["a market record time on a row without a capture", mover({
    matches: [], reason: "no_observations", trial: null, at_ms: null, book_ms: null, from_ms: null, open_ms: null,
    close_ms: null, midpoint: null, bid: null, ask: null, change_points: null, from_bid: null, from_ask: null,
  })],
])("offers no trial from an answer with %s", async (_, row) => {
  serve(answer([row]));
  mount();
  read();
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("button", { name: "Try on paper" })).toBeNull();
});

it.each([0, -1, 1.5, "60000", null])("offers no trial from an answer whose limit is %s", async max_age_ms => {
  serve(answer([mover()], { max_age_ms }));
  mount();
  read();
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("button", { name: "Try on paper" })).toBeNull();
});
