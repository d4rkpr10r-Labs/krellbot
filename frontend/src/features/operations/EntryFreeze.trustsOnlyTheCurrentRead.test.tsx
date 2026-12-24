/**
 * The freeze banner shows only what the newest read of the entry freeze
 * said. A read that fails, answers nonsense or misses its deadline shows the
 * status as unavailable, never as released; an older read that answers late,
 * or is aborted by a newer one, changes nothing.
 */
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

const FREEZE = "/api/v1/operations/entry-freeze";
const UNAVAILABLE = "Entry freeze status unavailable";
const FROZEN = "New entries frozen";

type Read = { path: string; signal: AbortSignal; answer: (body: unknown, status?: number) => void };

/** Each read waits for the test to answer it. A read can follow its signal, as fetch does, or ignore it. */
function controlledReads({ followAbort }: { followAbort: boolean }) {
  const reads: Read[] = [];
  vi.stubGlobal("fetch", vi.fn((path: string, init: RequestInit) => new Promise<Response>((resolve, reject) => {
    const signal = init.signal as AbortSignal;
    if (followAbort) signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    reads.push({ path, signal, answer: (body, status = 200) => resolve(Response.json(body, { status })) });
  })));
  return reads;
}

async function settle(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

function headline(): string | null {
  const banner = screen.queryByTestId("entry-freeze-banner");
  return banner && within(banner).getByText(/^(New entries frozen|Entry freeze status unavailable)$/).textContent;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function mount() {
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>);
}

it("shows a failed read as unavailable, never as released, until a good read answers", async () => {
  const reads = controlledReads({ followAbort: true });
  mount();
  await settle();
  reads[0].answer({ engaged: true, generation: 2 });
  await settle();
  expect(headline()).toBe(FROZEN);
  await settle(5_000);
  reads[1].answer({ code: "unavailable" }, 503);
  await settle();
  expect(headline()).toBe(UNAVAILABLE);
  await settle(5_000);
  reads[2].answer({ engaged: true, generation: 2 });
  await settle();
  expect(headline()).toBe(FROZEN);
  expect(reads.map(read => read.path)).toEqual([FREEZE, FREEZE, FREEZE]);
});

it("abandons a read that misses its deadline and shows the status as unavailable", async () => {
  const reads = controlledReads({ followAbort: true });
  mount();
  await settle();
  await settle(4_999);
  expect(reads[0].signal.aborted).toBe(false);
  expect(headline()).toBeNull();
  await settle(1);
  expect(reads[0].signal.aborted).toBe(true);
  expect(headline()).toBe(UNAVAILABLE);
});

it("never lets an older read that answers late replace a newer answer", async () => {
  const reads = controlledReads({ followAbort: false });
  mount();
  await settle();
  window.dispatchEvent(new Event("focus"));
  await settle();
  expect(reads).toHaveLength(2);
  expect(reads[0].signal.aborted).toBe(true);
  reads[1].answer({ engaged: false, generation: 2 });
  await settle();
  reads[0].answer({ engaged: true, generation: 1 });
  await settle();
  expect(headline()).toBeNull();
});

it("never marks the status unavailable when a newer read aborts an older one", async () => {
  const reads = controlledReads({ followAbort: true });
  mount();
  await settle();
  window.dispatchEvent(new Event("focus"));
  await settle();
  expect(reads[0].signal.aborted).toBe(true);
  expect(headline()).toBeNull();
  reads[1].answer({ engaged: true, generation: 2 });
  await settle();
  expect(headline()).toBe(FROZEN);
});

it.each([
  ["an engaged flag that is no boolean", { engaged: "yes", generation: 2 }],
  ["a released freeze without a generation", { engaged: false, generation: null }],
  ["a generation that is no whole number", { engaged: true, generation: 2.5 }],
  ["no answer body", null],
])("shows %s as unavailable", async (_case, body) => {
  const reads = controlledReads({ followAbort: true });
  mount();
  await settle();
  reads[0].answer(body);
  await settle();
  expect(headline()).toBe(UNAVAILABLE);
});

it("shows an engaged freeze whose generation cannot be read, and says so", async () => {
  const reads = controlledReads({ followAbort: true });
  mount();
  await settle();
  reads[0].answer({ engaged: true, generation: null });
  await settle();
  expect(headline()).toBe(FROZEN);
  expect(screen.getByText("Generation unavailable. Check workstation storage before release.")).toBeDefined();
});
