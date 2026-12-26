import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
// The workstation's own answers, pinned by tests/test_forecast_panel_examples.py.
import examples from "./forecastExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const BASE = "/api/v1/prediction-forecasts";
type State = "unlocked" | "locked" | "revealed";
type Row = (typeof examples.list_unlocked.forecasts)[number];

const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
const json = (body: unknown) => new Response(JSON.stringify(body));

/** A workstation in one split state. After an outcome check the list is `after`, when given. */
function workstation(state: State, after?: Row[]) {
  let checked = false;
  const posts: unknown[][] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.slice(BASE.length);
    if (init.method === "POST") {
      expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
      posts.push([path, JSON.parse(String(init.body))]);
      expect(path).toBe("/observe");
      checked = true;
      return json(examples.checked);
    }
    if (path === "/scores") return json(examples[`scores_${state}`]);
    return json(checked && after ? { forecasts: after } : examples[`list_${state}`]);
  }));
  return { posts };
}

async function open() {
  fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
  await screen.findByRole("heading", { name: /Declare forecasts/ });
}

const rechecks = () => screen.queryAllByRole("button", { name: /^Recheck outcome for/ }).map(b => b.textContent);

it("offers a recheck of each settled contract before the lock, through the outcome check", async () => {
  const disputed = copy(examples.list_unlocked.forecasts).map(row =>
    row.market_id === "TEST-A" ? { ...row, outcome: "disputed", target_yes: null } : row);
  const server = workstation("unlocked", disputed);
  render(<ForecastPanel />);
  await open();
  // Settled contracts only: a pending contract keeps its check, and a void one has neither.
  expect(rechecks()).toEqual(["Recheck outcome for TEST-A", "Recheck outcome for TRAIN-A", "Recheck outcome for TRAIN-B",
    "Recheck outcome for TRAIN-C"]);
  const row = () => within(screen.getByRole("list")).getAllByRole("listitem")
    .find(li => li.textContent?.startsWith("Kalshi · TEST-A"))!;
  expect(row().textContent).toContain("Settled YES");
  fireEvent.click(screen.getByRole("button", { name: "Recheck outcome for TEST-A" }));
  const done = await screen.findByText(/^Checked TEST-A/);
  expect(done.getAttribute("role")).toBe("status");
  expect(server.posts).toEqual([["/observe", { provider: "kalshi", market_id: "TEST-A" }]]);
  // The list shows what the workstation recorded, and a disputed contract offers no recheck.
  expect(row().textContent).toContain("Disputed");
  expect(row().textContent).not.toContain("Settled");
  expect(rechecks()).toEqual(["Recheck outcome for TRAIN-A", "Recheck outcome for TRAIN-B", "Recheck outcome for TRAIN-C"]);
});

it("offers one outcome check for a contract with a pending and a settled horizon", async () => {
  const [settled] = examples.list_unlocked.forecasts.filter(row => row.market_id === "TEST-A");
  const pending = { ...copy(settled), horizon: "1h", outcome: "pending", target_yes: null, outcome_ms: null,
    close_ms: undefined, event_ticker: undefined, events: undefined };
  const rows = [copy(settled), JSON.parse(JSON.stringify(pending))];
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    json(url.endsWith("/scores") ? examples.scores_unlocked : { forecasts: rows })));
  render(<ForecastPanel />);
  await open();
  expect(screen.getAllByRole("button", { name: /outcome for TEST-A$/ }).map(b => b.textContent))
    .toEqual(["Check outcome for TEST-A"]);
});

it("offers no recheck while the split is locked or after the reveal", async () => {
  for (const state of ["locked", "revealed"] as const) {
    const server = workstation(state);
    render(<ForecastPanel />);
    await open();
    // Locked, no outcome is shown. Revealed, settled outcomes are shown, and still none is offered for a recheck.
    const list = screen.getByRole("list").textContent ?? "";
    if (state === "locked") expect(list).not.toMatch(/Settled/);
    else expect(list).toMatch(/Settled/);
    expect(rechecks(), state).toEqual([]);
    expect(screen.queryByRole("button", { name: /outcome for/ }), state).toBeNull();
    expect(server.posts, state).toEqual([]);
    cleanup();
  }
});
