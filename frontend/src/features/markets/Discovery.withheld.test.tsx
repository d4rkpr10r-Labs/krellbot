import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { answer, mount, mover, serve } from "./discoveryFake";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

/** The row the workstation writes when the sealed forecast holdout lets a market offer no trial: its quote and
 * its new or closing soon match, with no window, mover or trial. */
const held = (reason: string) => mover({
  matches: ["new", "closing_soon"], reason, trial: null, change_points: null, from_ms: null, from_bid: null, from_ask: null,
});

it.each([
  ["forecast_withheld", "The frozen forecast evaluation withholds this market until its test set is revealed, so it offers no trial."],
  ["forecasts_unavailable", "The local forecast records could not be read, so no trial is offered. Open Forecast evaluation to check them."],
])("shows the quote of a market the forecast holdout gives no trial (%s) and says why", async (reason, words) => {
  serve(answer([held(reason)]));
  mount();
  fireEvent.click(screen.getByRole("button", { name: "Read watchlist feed" }));
  const feed = within(screen.getByRole("region", { name: "Discovery feed" }));
  expect(await feed.findByText(words)).toBeDefined();
  expect(feed.getByText(/^YES bid 0\.28 · ask 0\.3 · midpoint 0\.29 · book at/)).toBeDefined();
  expect(feed.getByText(/^New · Opened in the past 24 hours/)).toBeDefined();
  expect(feed.getByText(/^Closing soon · Closes in the next 24 hours/)).toBeDefined();
  expect(feed.queryByText(/^Mover · /)).toBeNull();
  expect(feed.queryByRole("button", { name: "Try on paper" })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});
