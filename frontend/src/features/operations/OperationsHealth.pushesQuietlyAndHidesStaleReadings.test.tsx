/**
 * Paper run health shows each push without a word, keeps the last reading
 * only while the browser reconnects, and hides it once the stream goes
 * quiet or closes. Only a lost connection is announced. A read once can be
 * abandoned, and its late answer is never shown. A pushed freeze change asks
 * the freeze panel to read again.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const freeze = vi.hoisted(() => ({
  value: null as null | { state: { engaged: boolean; generation: number } | undefined; refresh: () => void },
}));
vi.mock("./EntryFreeze", () => ({ useEntryFreeze: () => freeze.value }));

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
  push(data: unknown): void {
    this.readyState = FakeEventSource.OPEN;
    const text = typeof data === "string" ? data : JSON.stringify(data);
    for (const listener of this.listeners) listener(new MessageEvent("status", { data: text }));
  }
  fail(readyState: number): void {
    this.readyState = readyState;
    this.onerror?.();
  }
}

const AT = Date.UTC(2026, 11, 23, 15, 0, 30);
const NEXT = Date.UTC(2026, 11, 23, 16, 1);
function reading(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: 1,
    as_of_ms: AT,
    frozen: false,
    schedule: { enabled: true, error: false, offline: false, capacity: 2, period_ms: 3_600_000, next_tick_ms: NEXT },
    spot: [{ venue: "kraken", market: "SUIUSD", health: "refused", file_only: false, next_ms: NEXT }],
    events: [
      { venue: "kalshi", market: "KXTEST-1", eligible: true, health: "checked", last_ms: AT - 60_000, next_ms: NEXT },
      { venue: "kalshi", market: "KXTEST-2", eligible: false, health: "paused", last_ms: null, next_ms: null },
    ],
    ...overrides,
  };
}

async function settle(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function source(): FakeEventSource {
  return FakeEventSource.opened[FakeEventSource.opened.length - 1]!;
}

const panel = () => screen.getByTestId("ops-paper-health");
const announced = () => screen.getByRole("status").textContent;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  FakeEventSource.opened = [];
  freeze.value = null;
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("shows each push as a table and announces nothing while live", async () => {
  render(<OperationsHealth />);
  expect(source().url).toBe("/api/v1/operations/status/events");
  await act(async () => source().push(reading()));
  expect(screen.getByTestId("ops-health-connection").textContent).toBe("Live");
  expect(announced()).toBe("");
  const spot = screen.getByTestId("ops-health-spot");
  expect(spot.textContent).toContain("Kraken · SUI/USD");
  expect(spot.textContent).toContain("Check refused");
  const events = screen.getByTestId("ops-health-events");
  expect(events.textContent).toContain("Kalshi · KXTEST-1");
  expect(events.textContent).toContain("Checked");
  expect(events.textContent).toContain("Not due");
  expect(events.querySelector(`time[datetime="${new Date(NEXT).toISOString()}"]`)).not.toBeNull();
  expect(panel().textContent).toContain("Up to 2 event runs per check.");
  // The freeze panel shows the freeze; this panel does not repeat it.
  expect(panel().textContent).not.toMatch(/frozen|freeze/i);
  await act(async () => source().push(reading({ spot: [], events: [] })));
  expect(panel().textContent).toContain("No paper spot runs.");
  expect(panel().textContent).toContain("No paper event runs.");
  expect(announced()).toBe("");
});

it("keeps the last reading while reconnecting and hides it once the stream is quiet", async () => {
  render(<OperationsHealth />);
  await act(async () => source().push(reading()));
  await act(async () => source().fail(FakeEventSource.CONNECTING));
  expect(screen.getByTestId("ops-health-connection").textContent).toBe("Reconnecting…");
  expect(screen.queryByTestId("ops-health-spot")).not.toBeNull();
  expect(announced()).toBe("");
  await settle(SILENCE_MS);
  expect(screen.getByTestId("ops-health-connection").textContent).toBe("Updates stopped");
  expect(screen.queryByTestId("ops-health-spot")).toBeNull();
  expect(panel().textContent).toContain("Health unknown.");
  expect(announced()).toBe("Live updates stopped.");
  expect(source().readyState).toBe(FakeEventSource.CLOSED);
});

it("hides the reading at once when the stream closes or sends something unreadable", async () => {
  render(<OperationsHealth />);
  await act(async () => source().push(reading()));
  await act(async () => source().fail(FakeEventSource.CLOSED));
  expect(screen.queryByTestId("ops-health-spot")).toBeNull();
  expect(announced()).toBe("Live updates stopped.");

  fireEvent.click(screen.getByRole("button", { name: "Retry updates" }));
  expect(FakeEventSource.opened).toHaveLength(2);
  await act(async () => source().push(reading()));
  expect(announced()).toBe("");
  await act(async () => source().push(reading({ spot: [{ venue: "kraken", market: "SUIUSD", health: "checked" }] })));
  expect(screen.queryByTestId("ops-health-spot")).toBeNull();
  expect(source().readyState).toBe(FakeEventSource.CLOSED);
});

it("reads once on request and drops an answer that comes after the panel is gone", async () => {
  vi.stubGlobal("EventSource", undefined);
  const signals: AbortSignal[] = [];
  let answer: (response: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn((_: string, init: RequestInit) => {
    signals.push(init.signal!);
    return new Promise<Response>((resolve) => { answer = resolve; });
  }));
  const view = render(<OperationsHealth />);
  expect(announced()).toBe("Live updates stopped.");
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  expect(screen.getByRole("button", { name: "Reading…" }).getAttribute("aria-disabled")).toBe("true");
  await act(async () => answer(Response.json(reading())));
  expect(panel().textContent).toContain("Read once at");
  expect(screen.queryByTestId("ops-health-spot")).not.toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  view.unmount();
  expect(signals[1]!.aborted).toBe(true);
  await act(async () => answer(Response.json(reading())));
});

it("says so when a read once fails, and shows no reading", async () => {
  vi.stubGlobal("EventSource", undefined);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "session_required" }, { status: 401 })));
  render(<OperationsHealth />);
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  await settle();
  expect(announced()).toBe("Health could not be read.");
  expect(panel().textContent).toContain("Health unknown.");
});

it("keeps keyboard focus on Read once while it reads", async () => {
  vi.stubGlobal("EventSource", undefined);
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => undefined)));
  render(<OperationsHealth />);
  const read = screen.getByRole("button", { name: "Read once" });
  read.focus();
  fireEvent.click(read);
  // Marked, not disabled: a disabled button drops keyboard focus to the page.
  expect(read.textContent).toBe("Reading…");
  expect(read.getAttribute("aria-disabled")).toBe("true");
  expect(read).toHaveProperty("disabled", false);
  expect(document.activeElement).toBe(read);
  fireEvent.click(read);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("moves keyboard focus to the panel heading when Retry removes the buttons", async () => {
  render(<OperationsHealth />);
  await act(async () => source().fail(FakeEventSource.CLOSED));
  const retry = screen.getByRole("button", { name: "Retry updates" });
  retry.focus();
  fireEvent.click(retry);
  expect(screen.queryByRole("button", { name: "Retry updates" })).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Paper run health" }));
});

it("never announces again that live updates stopped when a read starts or succeeds", async () => {
  vi.stubGlobal("EventSource", undefined);
  let answer: (response: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { answer = resolve; })));
  render(<OperationsHealth />);
  expect(announced()).toBe("Live updates stopped.");
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  await act(async () => answer(Response.json({ code: "session_required" }, { status: 401 })));
  expect(announced()).toBe("Health could not be read.");
  fireEvent.click(screen.getByRole("button", { name: "Read once" }));
  expect(announced()).toBe("");
  await act(async () => answer(Response.json(reading())));
  expect(panel().textContent).toContain("Read once at");
  expect(announced()).toBe("");
});

it("never shows a next check when automatic checks are off or unknown", async () => {
  render(<OperationsHealth />);
  const off = { enabled: false, error: false, offline: false, capacity: 2, period_ms: 3_600_000, next_tick_ms: null };
  await act(async () =>
    source().push(reading({ schedule: off, spot: [{ venue: "kraken", market: "SUIUSD", health: "checked", file_only: false, next_ms: null }] })),
  );
  expect(panel().textContent).toContain("Automatic checks are off, so no next check is shown.");
  expect(screen.getByTestId("ops-health-spot").querySelector("time")).toBeNull();
  await act(async () => source().push(reading({ schedule: { ...off, enabled: null } })));
  expect(panel().textContent).toContain("Automatic checks could not be read");
});

it("asks the freeze panel to read again when a push says the freeze changed", async () => {
  const refresh = vi.fn();
  freeze.value = { state: { engaged: false, generation: 1 }, refresh };
  const view = render(<OperationsHealth />);
  await act(async () => source().push(reading()));
  expect(refresh).not.toHaveBeenCalled();
  await act(async () => source().push(reading({ frozen: true })));
  expect(refresh).toHaveBeenCalledTimes(1);
  await act(async () => source().push(reading({ frozen: true })));
  expect(refresh).toHaveBeenCalledTimes(1);
  freeze.value = { state: { engaged: true, generation: 2 }, refresh };
  view.rerender(<OperationsHealth />);
  await act(async () => source().push(reading({ frozen: true })));
  expect(refresh).toHaveBeenCalledTimes(1);
});
