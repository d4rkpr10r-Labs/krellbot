import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RiskControls } from "./RiskControls";

vi.mock("../../session", () => ({getCsrf: () => "local"}));
beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

const OUT_OF_DATE = "Prices out of date. Refresh risk checks to read the loss again.";
const noRuns = {schema_version: 1, runs: []};
const noFamilies = {
  schema_version: 1, revision: 0, families: [], usage: [], limits: [], unknown_units: [], unknown_markets: [],
};
// One USD loss with 100 ms left on its figure.
const loss = {
  schema_version: 1, revision: 3, frozen: false, max_age_seconds: 300, limits: {USD: "5"},
  usage: {USD: {state: "clear", loss: "2.5"}}, fresh_for_ms: {USD: 100},
};

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const row = () => screen.getByText(/^USD · loss/).textContent;

it("keeps a figure's deadline when a save is refused because the settings changed elsewhere", async () => {
  const requests = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") return {ok: false, status: 409, json: async () => ({})};
    const route = path.split("/").pop();
    const body = route === "global-loss" ? loss : route === "protections" ? noRuns : noFamilies;
    return {ok: true, status: 200, json: async () => body};
  });
  vi.stubGlobal("fetch", requests);
  render(<RiskControls refreshKey={0} onChange={vi.fn()} />);
  await wait(40);
  expect(row()).toBe("USD · loss 2.5 · limit 5 · Within limit");

  fireEvent.click(screen.getByText("Save loss limits"));
  await wait(0);
  expect(screen.getByText("Settings changed elsewhere. Reload before saving.")).toBeTruthy();
  await wait(59);
  expect(row()).toBe("USD · loss 2.5 · limit 5 · Within limit");
  await wait(1);
  expect(row()).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
  expect(requests.mock.calls.filter(([, init]) => init?.method === "PUT")).toHaveLength(1);
});
