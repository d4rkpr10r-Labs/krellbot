import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotStopVariant } from "./SpotStopVariant";
import type { PaperRun } from "./client";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const sha = "f".repeat(64);
const csv = "ts_ms,open,high,low,close,volume\n100000,10,12,8,9,100\n160000,9,10,8,8,100";
async function inspect(scenario = sha) {
  const run = { venue: "kraken", pair: "SUIUSD", pack_id: "test" } as PaperRun;
  const replay = {
    ...run,
    schema_version: "1",
    status: "simulated",
    stop_model: { id: "static_v1" },
    bar_count: 2,
    first_stop: { index: 1, bar_ts: 100000, trigger: "9", price: "8" },
    scenario_sha256: sha,
  };
  const answer = {
    schema_version: "1",
    status: "inspected",
    scenario_sha256: scenario,
    index: 1,
    bar_ts_ms: 100000,
    interval_ms: 60000,
    source: "unverified_csv",
    size: "unknown",
    stop: "9",
    take_profit: "11",
    first: "unknown",
    child_ts_ms: 100000,
    csv_sha256: sha,
    inspection_sha256: sha,
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(replay))
    .mockResolvedValueOnce(Response.json(answer));
  vi.stubGlobal("fetch", fetch);
  render(<SpotStopVariant run={run} />);
  fireEvent.click(screen.getByText("Replay a stop rule"));
  fireEvent.click(screen.getByRole("button", { name: "Run stop replay" }));
  fireEvent.click(await screen.findByText("Inspect a bar"));
  expect((screen.getByLabelText("Stop price") as HTMLInputElement).value).toBe("9");
  fireEvent.change(screen.getByLabelText("Take-profit price"), { target: { value: "11" } });
  fireEvent.change(screen.getByLabelText("Lower-timeframe CSV"), { target: { value: csv } });
  fireEvent.click(screen.getByRole("button", { name: "Check order" }));
  return fetch;
}

it("inspects a hypothetical bracket using the selected replay and preserves ambiguity", async () => {
  const fetch = await inspect();
  expect((await screen.findByText(/Order unknown/)).textContent).toMatch(/same candle/i);
  const [url, req] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/intrabar-detail");
  expect(req.headers["X-Krellbot-CSRF"]).toBe("test-token");
  expect(JSON.parse(req.body)).toMatchObject({
    scenario_sha256: sha,
    index: 1,
    csv,
    stop: "9",
    take_profit: "11",
  });
  fireEvent.change(screen.getByLabelText("Stop price"), { target: { value: "7" } });
  expect(screen.queryByText(/Order unknown/)).toBeNull();
});

it("refuses a result bound to a different replay", async () => {
  await inspect("0".repeat(64));
  expect((await screen.findByRole("alert")).textContent).toMatch(/verify/);
  expect(screen.queryByText(/Order unknown/)).toBeNull();
});
