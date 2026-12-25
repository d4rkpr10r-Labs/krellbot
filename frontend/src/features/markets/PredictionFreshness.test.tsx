import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionRunsPanel } from "./PaperMarkets";
import { forecastWindow, rotation, observationAge } from "./predictionFreshness";

const now = Date.UTC(2026, 11, 13, 13, 0);
const hour = 3600000;
const schedule = {
  next_tick_ms: now + 60000, enabled: true, prediction_offline: false, tick_interval_ms: hour, max_prediction_runs: 2,
};

const runs = ["f", "a", "e", "d", "b", "c"].map((run_id, i) => ({
  run_id, state: "armed", provider: i % 2 === 0 ? "kalshi" : "polymarket", market_id: "42",
  last_check_ms: now - 501, expires_at_ms: now + hour, capital: "10", source: "test", probability_yes: "0.6",
  minimum_edge: "0.02", as_of_ms: now - 50000, last_decision: { status: "waiting", decision_book_ms: now - 10000 },
  account: { positions: [], orders: [], cash: "10", available: "10", reserved: "0", realized_pnl: "0", fees: "0" },
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it("six runs share two slots across providers in least-recently-checked order", () => {
  const slots = rotation(runs, schedule, now);
  expect([...slots.keys()]).toEqual(["a", "b", "c", "d", "e", "f"]);
  expect([...slots.values()].map(s => s.nextMs)).toEqual(
    [0, 0, 1, 1, 2, 2].map(n => schedule.next_tick_ms + n * hour),
  );
  expect(slots.get("f")?.cycleMs).toBe(3 * hour);
  expect(rotation([{...runs[0], last_check_ms: 0}, ...runs.slice(1)], schedule, now).keys().next().value).toBe("f");
});

it("counts stopped runs with positions and paused reservations but excludes idle stops", () => {
  const [f, a, e] = runs;
  const work = [
    { ...f, state: "paused", account: { ...f.account, reserved: "0.10" } },
    { ...a, state: "stopped", account: { ...a.account, reserved: "0.00" } },
    { ...e, state: "stopped", account: { ...e.account, positions: [{}] } },
  ];
  expect([...rotation(work, schedule, now).keys()]).toEqual(["e", "f"]);
});

it("avoids guessing when offline, late, missing a schedule or facing clock skew", () => {
  for (const state of [null, { ...schedule, enabled: false }, { ...schedule, prediction_offline: true },
    { ...schedule, next_tick_ms: now }, { ...schedule, max_prediction_runs: 0 }]) {
    expect(rotation(runs, state, now).size).toBe(0);
  }
  expect(observationAge(undefined, now)).toBe("unknown");
  expect(observationAge(now + 100, now)).toContain("clock");
});

it("requires time for a later observation and respects retained signal age", () => {
  expect(forecastWindow(now, now + 61000, now + 60000)).toContain("may arrive");
  expect(forecastWindow(now, now + 60000, now + 60000)).toContain("too late");
  expect(forecastWindow(now, now + 60000, now + 59999)).toContain("too late");
  // A retained signal allows the first book in a new check to supply the later observation.
  expect(forecastWindow(now, now + 1001, now + 1000, now - 1)).toContain("may arrive");
  expect(forecastWindow(now, now + 1000, now + 1000, now - 1)).toContain("too late");
  expect(forecastWindow(now, now + hour, now + 60000, now - 5000)).toContain("signal");
  expect(forecastWindow(now, now - 1, null)).toContain("expired");
  expect(forecastWindow(now, now + hour, null)).toContain("unknown");
});

it("shows age and rotation without claiming a provider response or re-fetching per card", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(now);
  const fetch = vi.fn(async (path: string) => Response.json(
    path.endsWith("/runs") ? { runs } : { schema_version: "1", scheduler: schedule },
  ));
  vi.stubGlobal("fetch", fetch);
  await act(async () => { render(<PredictionRunsPanel initiallyOpen />); });
  const card = within(screen.getByRole("article", { name: "f" }));
  expect(card.getByText(/Book observation/).textContent).toContain("10 s old");
  expect(card.getByText(/Estimated next check/).textContent).toContain("3 hours");
  expect(card.getByText(/too late/)).toBeDefined();
  expect(card.getByText(/Last checked/)).toBeDefined();
  await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
  expect(card.getByText(/Book observation/).textContent).toContain("1 min old");
  expect(card.getByText(/Next check unknown/)).toBeDefined();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("updates the open setup estimate when its earliest slot elapses", async () => {
  const { EventContract } = await import("../paper/PaperContract");
  vi.useFakeTimers();
  vi.setSystemTime(now);
  const fetch = vi.fn(async () => Response.json({
    schema_version: "1", scheduler: { ...schedule, next_tick_ms: Date.now() < now + 60000 ? now + 60000 : now + hour + 60000 },
  }));
  vi.stubGlobal("fetch", fetch);
  await act(async () => {
    render(<EventContract provider="kalshi" market="EX" closeTime={new Date(now + 100000).toISOString()} />);
  });
  expect(screen.queryByText(/closes before or at/)).toBeNull();
  await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
  expect(screen.getByText(/closes before or at/)).toBeDefined();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("does not request a rotation for an idle stopped run and keeps the manual controls", async () => {
  const fetch = vi.fn(async (path: string) => Response.json(
    path.endsWith("/runs") ? { runs: [{ ...runs[0], state: "stopped" }] } : { schema_version: "1", scheduler: schedule },
  ));
  vi.stubGlobal("fetch", fetch);
  await act(async () => { render(<PredictionRunsPanel initiallyOpen />); });
  expect(screen.getByText("No scheduled work for this run.")).toBeDefined();
  expect(screen.getByRole("button", {name: "Check market now"})).toBeDefined();
  expect(screen.getByText("Replay this pack")).toBeDefined();
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/api/v1/prediction-paper/runs"]);
});

it("does not re-read the schedule in a loop when a wrong clock puts the slot weeks away", async () => {
  const { EventContract } = await import("../paper/PaperContract");
  vi.useFakeTimers();
  vi.setSystemTime(now);
  // Past 2^31 ms a browser timer fires at once.
  const fetch = vi.fn(async () => Response.json({
    schema_version: "1", scheduler: { ...schedule, next_tick_ms: now + 2 ** 31 + 60000 },
  }));
  vi.stubGlobal("fetch", fetch);
  await act(async () => {
    render(<EventContract provider="kalshi" market="EX" closeTime={new Date(now + 100000).toISOString()} />);
  });
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("says a run is not checked yet and that the estimate leaves out the observation worker", async () => {
  vi.setSystemTime(now);
  vi.stubGlobal("fetch", vi.fn(async (path: string) => Response.json(
    path.endsWith("/runs") ? { runs: [{ ...runs[0], last_check_ms: 0, last_decision: null }] }
      : { schema_version: "1", scheduler: schedule },
  )));
  await act(async () => { render(<PredictionRunsPanel initiallyOpen />); });
  expect(screen.getByText(/Last checked · not yet/)).toBeDefined();
  expect(screen.getByText(/Estimated next check/).textContent).toContain("An observation worker, if running, checks sooner.");
});
