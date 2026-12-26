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
type Row = {state: string; loss: string | null};
const report = (limits: Record<string, string>, usage: Record<string, Row>, fresh: unknown) =>
  ({schema_version: 1, revision: 3, frozen: false, max_age_seconds: 300, limits, usage, fresh_for_ms: fresh});
const usd = (loss: string, left: unknown) => report({USD: "5"}, {USD: {state: "clear", loss}}, {USD: left});

/** Serves each loss read the next answer, which may be a promise; the other checks read as empty. */
function serve(...answers: (object | Promise<object>)[]) {
  const reads = vi.fn(async (path: string) => {
    const route = path.split("/").pop();
    const body = route === "global-loss" ? await answers.shift() : route === "protections" ? noRuns : noFamilies;
    return {ok: true, status: 200, json: async () => body};
  });
  vi.stubGlobal("fetch", reads);
  render(<RiskControls refreshKey={0} onChange={vi.fn()} />);
  return reads;
}

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const row = (unit: string) => screen.getByText(new RegExp("^" + unit + " · loss")).textContent;

it("withdraws each currency's loss and status at its own deadline and says to refresh", async () => {
  const reads = serve(report({USD: "5", pUSD: "2", USDT: "10", USDC: "7"}, {
    USD: {state: "clear", loss: "3.000000000000000001"}, pUSD: {state: "breach", loss: "2.05"},
    USDT: {state: "clear", loss: "0"}, USDC: {state: "stale", loss: null},
  }, {USD: 55, pUSD: 110, USDT: null, USDC: 0}));
  await wait(0);
  expect(row("USD")).toBe("USD · loss 3.000000000000000001 · limit 5 · Within limit");
  expect(row("pUSD")).toBe("pUSD · loss 2.05 · limit 2 · Limit reached");
  expect(row("USDC")).toBe("USDC · loss unknown · limit 7 · Prices out of date");
  await wait(54);
  expect(row("USD")).toBe("USD · loss 3.000000000000000001 · limit 5 · Within limit");
  await wait(1);
  expect(row("USD")).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
  expect(row("pUSD")).toBe("pUSD · loss 2.05 · limit 2 · Limit reached");
  await wait(55);
  expect(row("pUSD")).toBe("pUSD · loss unknown · limit 2 · " + OUT_OF_DATE);
  await wait(3_600_000);
  // Without an open holding the loss rests on no price.
  expect(row("USDT")).toBe("USDT · loss 0 · limit 10 · Within limit");
  expect(row("USDC")).toBe("USDC · loss unknown · limit 7 · Prices out of date");
  expect(screen.getByText("No freeze at last check")).toBeTruthy();
  // Withdrawing reads and writes nothing.
  expect(reads).toHaveBeenCalledTimes(3);
});

it("counts the deadline from when the request went out, so a slow answer is not shown longer", async () => {
  let answer!: (body: object) => void;
  serve(new Promise<object>(resolve => { answer = resolve; }));
  await wait(40);
  await act(async () => { answer(usd("1.5", 100)); });
  expect(row("USD")).toBe("USD · loss 1.5 · limit 5 · Within limit");
  await wait(59);
  expect(row("USD")).toBe("USD · loss 1.5 · limit 5 · Within limit");
  await wait(1);
  expect(row("USD")).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
});

it("keeps the newer answer and its deadline when an older one arrives after it", async () => {
  let older!: (body: object) => void;
  serve(new Promise<object>(resolve => { older = resolve; }), usd("2.5", 50));
  await wait(0);
  fireEvent.click(screen.getByText("Refresh risk checks"));
  await wait(0);
  expect(row("USD")).toBe("USD · loss 2.5 · limit 5 · Within limit");
  await act(async () => { older(usd("9.9", 300_000)); });
  await wait(50);
  expect(row("USD")).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
  expect(screen.queryByText(/9\.9/)).toBeNull();
});

it.each([
  ["at once when the page shows again", () => document.dispatchEvent(new Event("visibilitychange"))],
  ["at once on focus", () => window.dispatchEvent(new Event("focus"))],
  ["at once on pageshow", () => window.dispatchEvent(new Event("pageshow"))],
  ["within a second otherwise", () => vi.advanceTimersByTime(1000)],
])("withdraws a loss whose deadline passed while the computer slept, %s", async (_name, wake) => {
  serve(usd("2.5", 200_000));
  await wait(0);
  expect(row("USD")).toBe("USD · loss 2.5 · limit 5 · Within limit");
  // The page's clock can stand still while the computer sleeps. The wall clock moves on.
  vi.setSystemTime(Date.now() + 250_000);
  act(() => { wake(); });
  expect(row("USD")).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
});

it("withdraws a loss on time by the page's clock when the wall clock is set back", async () => {
  serve(usd("2.5", 100));
  await wait(0);
  vi.setSystemTime(Date.now() - 3_600_000);
  await wait(99);
  expect(row("USD")).toBe("USD · loss 2.5 · limit 5 · Within limit");
  await wait(1);
  expect(row("USD")).toBe("USD · loss unknown · limit 5 · " + OUT_OF_DATE);
});

it.each([
  ["no deadline list", null],
  ["no deadline for a currency", {}],
  ["a negative deadline", {USD: -1}],
  ["a fractional deadline", {USD: 0.5}],
  ["a deadline past the age limit", {USD: 300_001}],
  ["a deadline as text", {USD: "55"}],
])("refuses a report with %s instead of showing its loss as current", async (_name, fresh) => {
  serve(report({USD: "5"}, {USD: {state: "clear", loss: "2.5"}}, fresh));
  await wait(0);
  expect(screen.getByText(/Could not confirm the current settings/)).toBeTruthy();
  expect(screen.queryByText(/^USD · loss/)).toBeNull();
});
