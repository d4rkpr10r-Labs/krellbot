/**
 * Operations shows the last capture pass beside paper run health, apart from the automatic paper checks: a fresh
 * pass never makes the schedule look on or healthy, the schedule never makes capture look on, and a record that
 * does not hold together shows as unknown without hiding the paper reading. It says "last seen", never that capture
 * goes on, and shows a 95% age only from complete coverage.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("./EntryFreeze", () => ({ useEntryFreeze: () => null }));

import { OperationsHealth, SILENCE_MS } from "./OperationsHealth";

class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static opened: FakeEventSource[] = [];
  readyState = FakeEventSource.CONNECTING;
  onerror: (() => void) | null = null;
  private listeners: ((event: MessageEvent<string>) => void)[] = [];
  constructor(public url: string) {
    FakeEventSource.opened.push(this);
  }
  addEventListener(type: string, listener: (event: MessageEvent<string>) => void): void {
    if (type === "status") this.listeners.push(listener);
  }
  close(): void {
    this.readyState = FakeEventSource.CLOSED;
  }
  send(text: string): void {
    this.readyState = FakeEventSource.OPEN;
    for (const listener of this.listeners) listener(new MessageEvent("status", { data: text }));
  }
  push(data: unknown): void {
    this.send(JSON.stringify(data));
  }
}

const AT = Date.UTC(2026, 11, 23, 15, 0, 30);
const ON = { enabled: true, error: false, offline: false, capacity: 2, period_ms: 3_600_000, next_tick_ms: AT + 60_000 };
const PASS = {
  state: "recent",
  source: "terminal",
  once: false,
  at_ms: AT - 4_000,
  result: "captured",
  limits: { kalshi: 4, polymarket: 6 },
  budget: { kalshi: 1, polymarket: 1 },
  spot_budget: 2,
  checked: 2,
  captured: 1,
  gaps: 1,
  due: 3,
  paused: [],
  age: { watched: 20, closed: 0, unknown: 0, shortfall: 1, p95_ms: 12_400 },
};

function reading(schedule: Record<string, unknown>, capture?: unknown) {
  return {
    schema_version: 1,
    as_of_ms: AT,
    frozen: false,
    schedule,
    spot: [{ venue: "kraken", market: "SUIUSD", health: "checked", file_only: false, next_ms: null }],
    events: [],
    ...(capture === undefined ? {} : { capture }),
  };
}

const source = () => FakeEventSource.opened[FakeEventSource.opened.length - 1]!;
const capture = () => screen.getByTestId("ops-capture").textContent ?? "";
const health = () => screen.getByTestId("ops-paper-health").textContent ?? "";

async function show(schedule: Record<string, unknown>, value?: unknown) {
  await act(async () => source().push(reading(schedule, value)));
}

beforeEach(() => {
  FakeEventSource.opened = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each([
  [false, "Automatic checks are off, so no next check is shown."],
  [null, "Automatic checks could not be read, so no next check is shown."],
])("a fresh capture pass never makes automatic checks that are %s look on", async (enabled, said) => {
  render(<OperationsHealth />);
  await show({ ...ON, enabled, next_tick_ms: null }, PASS);
  expect(health()).toContain(said);
  expect(health()).not.toMatch(/every 60 min|capture|Last seen/i);
  expect(capture()).toContain("Last seen: the terminal worker at");
  expect(capture()).toContain("This shows its last pass only, not whether capture goes on.");
  expect(capture()).toContain("That pass: 2 checked · 1 captured · 1 gap recorded · 3 still due.");
  expect(capture()).toContain(
    "It ran with at most 1 due watch on each venue per pass, 4 requests a second to Kalshi and 6 to Polymarket, "
      + "and up to 2 spot books on each exchange.",
  );
  expect(capture()).toContain(
    "Observation age at that pass: 19 of 20 open watched markets under 30 seconds old, and 95% at most 13 seconds old.",
  );
  expect(capture()).not.toMatch(/Automatic checks|next check|running/i);
  expect(screen.getByTestId("ops-capture").querySelector(`time[datetime="${new Date(AT - 4_000).toISOString()}"]`))
    .not.toBeNull();
  // The connection notice stays the page's one status region.
  expect(screen.getAllByRole("status")).toHaveLength(1);
});

it.each([null, undefined])("automatic checks that are on never make capture look on (record %s)", async (value) => {
  render(<OperationsHealth />);
  await show(ON, value);
  expect(health()).toContain("Automatic checks every 60 min.");
  expect(capture()).toContain("No readable record of a capture pass, so whether capture goes on is unknown.");
  expect(capture()).not.toMatch(/Last seen|checked|requests a second|running/i);
});

it.each([
  ["more captured than checked", { ...PASS, captured: 3 }],
  ["more checked than the unpaused budget", { ...PASS, paused: ["kalshi"] }],
  ["a 95% age beside an unknown one", { ...PASS, age: { ...PASS.age, unknown: 1, shortfall: 2, p95_ms: 5 } }],
  ["a 95% age the shortfall contradicts", { ...PASS, age: { ...PASS.age, p95_ms: 30_000 } }],
  ["no 95% age from complete coverage", { ...PASS, age: { ...PASS.age, p95_ms: null } }],
  ["an age from the Markets page", { ...PASS, source: "page", spot_budget: 0 }],
  ["a count that is true", { ...PASS, gaps: true }],
  ["a market name", { ...PASS, market: "KXPRIVATE" }],
  ["counts on a quiet record", { state: "quiet", source: "page", once: false, at_ms: AT, checked: 2 }],
  ["an unknown state", { state: "running" }],
  ["a string", "recent"],
  ["a list", []],
])("a record with %s shows as unknown and keeps the paper reading", async (_, value) => {
  render(<OperationsHealth />);
  await show(ON, value);
  expect(capture()).toContain("No readable record of a capture pass, so whether capture goes on is unknown.");
  expect(capture()).not.toMatch(/KXPRIVATE|Last seen|still due/);
  expect(screen.getByTestId("ops-health-spot").textContent).toContain("Kraken · SUI/USD");
});

it("shows a 95% age only from complete coverage, and says a page pass works out none", async () => {
  render(<OperationsHealth />);
  await show(ON, { ...PASS, age: { watched: 20, closed: 2, unknown: 2, shortfall: 3, p95_ms: null } });
  expect(capture()).toContain(
    "Observation age at that pass: 15 of 18 open watched markets under 30 seconds old. "
      + "2 had no usable observation, so the age 95% stay under is unknown.",
  );
  await show(ON, { ...PASS, age: { watched: 2, closed: 2, unknown: 0, shortfall: 0, p95_ms: null } });
  expect(capture()).toContain("No watched market was still trading at that pass, so there is no observation age.");
  // With nothing watched, the panel never suggests that some market was.
  await show(ON, {
    ...PASS, checked: 0, captured: 0, gaps: 0, due: 0, age: { watched: 0, closed: 0, unknown: 0, shortfall: 0, p95_ms: null },
  });
  expect(capture()).toContain("The watchlist was empty at that pass, so there is no observation age.");
  expect(capture()).not.toMatch(/still trading/);
  const { age: _age, ...ageless } = PASS;
  await show(ON, ageless);
  expect(capture()).toContain("Observation age at that pass is unknown.");
  await show(ON, { ...ageless, source: "page", spot_budget: 0, limits: { kalshi: 10, polymarket: 10 } });
  expect(capture()).toContain("Last seen: the Markets page at");
  expect(capture()).toContain("10 requests a second to Kalshi and 10 to Polymarket, and no spot books.");
  expect(capture()).toContain("Only the terminal worker works out observation age.");
  await show(ON, { ...ageless, once: true, paused: ["polymarket"], checked: 1, captured: 1, gaps: 0, due: 0 });
  expect(capture()).toContain("Last seen: a single pass of the terminal worker at");
  // The pass's own paper check can meet the failures that pause a venue, so it never says that venue was asked nothing.
  expect(capture()).toContain("Polymarket was paused after provider failures, so that pass captured nothing there.");
  expect(capture()).not.toMatch(/asked/);
  expect(capture()).toContain("That pass: 1 checked · 1 captured · 0 gaps recorded · 0 still due.");
  await show(ON, { ...ageless, paused: ["kalshi", "polymarket"], checked: 0, captured: 0, gaps: 0, due: 2 });
  expect(capture()).toContain(
    "Kalshi and Polymarket were paused after provider failures, so that pass captured nothing there.",
  );
});

it("shows only who ran the last pass and when once it is quiet, and nothing past the clock", async () => {
  render(<OperationsHealth />);
  await show(ON, { state: "quiet", source: "page", once: false, at_ms: AT - 45_000 });
  // Counted from the pass itself, so the reading time beside it, up to ten seconds older, never contradicts it. A
  // pass whose record could not be written still ended, so it never says that none did.
  expect(capture()).toContain(
    "No later pass was seen in the 30 seconds after it, so whether capture keeps up is unknown.",
  );
  expect(capture()).not.toMatch(/has ended|this reading/);
  expect(capture()).toContain("Last seen: the Markets page at");
  expect(capture()).not.toMatch(/checked|requests a second|Observation age/);
  await show(ON, { state: "clock_error" });
  expect(capture()).toContain(
    "The last capture pass is dated after this computer's clock, so it is not shown and whether capture goes on is unknown.",
  );
  expect(capture()).not.toContain("Last seen");
});

it.each([
  ["busy", "That pass captured nothing: another capture was under way in this home."],
  // A store failure can end a pass after it saved some captures.
  ["failed", "That pass hit an error while capturing, so how much it captured and which watches are due are unknown."],
  ["offline", "Offline sample mode was on, so that pass captured nothing."],
])("a %s pass shows no counts", async (result, said) => {
  const { checked: _c, captured: _p, gaps: _g, due: _d, paused: _s, age: _a, ...base } = PASS;
  render(<OperationsHealth />);
  await show(ON, { ...base, result });
  expect(capture()).toContain(said);
  expect(capture()).toContain("4 requests a second to Kalshi and 6 to Polymarket");
  expect(capture()).not.toMatch(/still due|Observation age|paused/);
});

const NONE = "There is no current reading, so whether capture goes on is unknown.";

it("adds nothing to the capture panel until the first reading, and says there is no reading without a stream", async () => {
  render(<OperationsHealth />);
  const panel = screen.getByTestId("ops-capture");
  const before = panel.textContent;
  expect(screen.getByRole("heading", { name: "Continuous capture" })).toBeTruthy();
  expect(before).not.toMatch(/unknown|Last seen/);
  await show(ON, PASS);
  expect(capture()).toContain("Last seen");
  cleanup();
  vi.stubGlobal("EventSource", undefined);
  render(<OperationsHealth />);
  expect(capture()).toContain(NONE);
  expect(capture()).not.toMatch(/No readable record/);
});

it("says only that there is no current reading once updates stop or a push cannot be read at all", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  render(<OperationsHealth />);
  await show(ON, PASS);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(SILENCE_MS);
  });
  expect(health()).toContain("Health unknown.");
  expect(capture()).toContain(NONE);
  expect(capture()).not.toMatch(/No readable record|Last seen/);
  fireEvent.click(screen.getByRole("button", { name: "Retry updates" }));
  await show(ON, PASS);
  expect(capture()).toContain("Last seen");
  await act(async () => source().send("{not a reading"));
  expect(health()).toContain("Health unknown.");
  expect(capture()).toContain(NONE);
  expect(capture()).not.toMatch(/No readable record|Last seen/);
});

it("says only that there is no current reading when a single read fails", async () => {
  vi.stubGlobal("EventSource", undefined);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "session_required" }, { status: 401 })));
  render(<OperationsHealth />);
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  await waitFor(() => expect(health()).toContain("Health could not be read."));
  expect(capture()).toContain(NONE);
  expect(capture()).not.toMatch(/No readable record/);
});

it("shows a whole capture record from a reading whose paper part cannot be read", async () => {
  render(<OperationsHealth />);
  await act(async () => source().push({ ...reading(ON, PASS), schema_version: 2 }));
  expect(health()).toContain("Health unknown.");
  expect(capture()).toContain("Last seen: the terminal worker at");
  expect(capture()).toContain("That pass: 2 checked · 1 captured · 1 gap recorded · 3 still due.");
  // Its capture part alone decides what the panel says.
  fireEvent.click(screen.getByRole("button", { name: "Retry updates" }));
  await act(async () => source().push({ ...reading(ON, null), schema_version: 2 }));
  expect(capture()).toContain("No readable record of a capture pass, so whether capture goes on is unknown.");
  // A single read does the same.
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...reading(ON, PASS), schedule: {} })));
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  await waitFor(() => expect(health()).toContain("Health could not be read."));
  expect(capture()).toContain("Last seen: the terminal worker at");
  expect(capture()).not.toContain(NONE);
});
