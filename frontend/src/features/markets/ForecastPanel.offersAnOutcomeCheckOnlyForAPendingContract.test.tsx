import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
// The workstation's own answers, pinned by tests/test_forecast_panel_examples.py.
import examples from "./forecastExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Row = (typeof examples.list_unlocked.forecasts)[number];

const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
const json = (body: unknown) => new Response(JSON.stringify(body));

/** An unlocked workstation that lists `rows`. Nothing may be posted. */
function workstation(rows: Row[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    expect(init.method ?? "GET").toBe("GET");
    return json(url.endsWith("/scores") ? examples.scores_unlocked : { forecasts: rows });
  }));
}

async function open() {
  fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
  await screen.findByRole("heading", { name: /Declare forecasts/ });
}

// Any outcome control, whatever its first word.
const controls = (market = "") =>
  screen.queryAllByRole("button", { name: new RegExp("outcome for " + market) }).map(b => b.textContent);

it("offers no outcome control before the lock for a contract whose forecasts are all settled", async () => {
  const rows = copy(examples.list_unlocked.forecasts);
  workstation(rows);
  render(<ForecastPanel />);
  await open();
  const settled = rows.filter(row => row.outcome === "settled").map(row => row.market_id);
  expect(settled).toEqual(["TEST-A", "TRAIN-A", "TRAIN-B", "TRAIN-C"]);
  for (const market of settled) expect(controls(market + "$"), market).toEqual([]);
  expect(controls()).toEqual(["Check outcome for PENDING", "Check outcome for SKIPPED"]);
});

it("offers one outcome check for a contract with a pending and a settled horizon", async () => {
  const [settled] = examples.list_unlocked.forecasts.filter(row => row.market_id === "TEST-A");
  const pending = { ...copy(settled), horizon: "1h", outcome: "pending", target_yes: null, outcome_ms: null,
    close_ms: undefined, event_ticker: undefined, events: undefined };
  workstation([copy(settled), copy(pending) as Row]);
  render(<ForecastPanel />);
  await open();
  expect(controls("TEST-A$")).toEqual(["Check outcome for TEST-A"]);
});
