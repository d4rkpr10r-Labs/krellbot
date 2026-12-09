/**
 * "Connecting…" lasts at most 13 s. A start and the reading of why it failed
 * share the start's 10 s deadline; the home read gets what is left of it,
 * but never less than 3 s, so a start that answers just in time still gets a
 * real read.
 *
 * - A start that never answers: at 10 s the screen is the notice for
 *   Krellbot not answering, and the probe sends nothing (no time is left).
 * - A home read that never answers: the wizard when its time is up, as for a
 *   read that fails. A read still out then never counts.
 * - The first read to show a paper run or a saved strategy opens the
 *   workspace at once, without waiting for the other read.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { firstScreenAfterStart, type FirstScreen, type HomeReader } from "./firstScreen";
import type { PaperArmedView } from "./features/paper/client";

const NEVER = new Promise<never>(() => undefined);

const ARMED: PaperArmedView = {
  schema_version: "1",
  armed: true,
  records: [{ venue: "kraken", pair: "XXBTZUSD", mode: "paper", pack_id: "p", entries_paused: false }],
};

function home(over: Partial<HomeReader> = {}): HomeReader {
  return {
    listArmed: vi.fn(async (): Promise<PaperArmedView> => ({ schema_version: "1", armed: false, records: [] })),
    listOwnedDrafts: vi.fn(async () => []),
    ...over,
  };
}

let fetchCalls = 0;

beforeEach(() => {
  window.localStorage.clear();
  fetchCalls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      fetchCalls += 1;
      return Response.json({ detail: "unused" }, { status: 404 });
    }),
  );
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function settled(screen: Promise<FirstScreen>): { value: FirstScreen | null } {
  const box: { value: FirstScreen | null } = { value: null };
  void screen.then((value) => {
    box.value = value;
  });
  return box;
}

describe("the first screen within the session start's deadline", () => {
  it("is the notice for Krellbot not answering when the start never answers", async () => {
    const result = settled(firstScreenAfterStart(NEVER, Date.now(), home()));

    await vi.advanceTimersByTimeAsync(9_999);
    expect(result.value).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(result.value).toEqual({ kind: "notice", problem: "unreachable" });
    expect(fetchCalls).toBe(0);
  });

  it("is the wizard when the home read never answers", async () => {
    const reader = home({ listArmed: vi.fn(() => NEVER), listOwnedDrafts: vi.fn(() => NEVER) });
    const result = settled(firstScreenAfterStart(Promise.resolve(true), Date.now(), reader));

    await vi.advanceTimersByTimeAsync(9_999);
    expect(result.value).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(result.value).toEqual({ kind: "wizard" });
    expect(reader.listArmed).toHaveBeenCalledTimes(1);
  });

  it("gives the home read 3 s when the start answers near its deadline", async () => {
    const reader = home({
      listArmed: vi.fn(
        () =>
          new Promise<PaperArmedView>((resolve) => {
            setTimeout(() => resolve(ARMED), 2_500);
          }),
      ),
      listOwnedDrafts: vi.fn(() => NEVER),
    });
    const lateStart = new Promise<boolean>((resolve) => {
      setTimeout(() => resolve(true), 9_500);
    });
    const result = settled(firstScreenAfterStart(lateStart, Date.now(), reader));

    // The paper run shows at 12 s, past the start's 10 s deadline.
    await vi.advanceTimersByTimeAsync(11_999);
    expect(result.value).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(result.value).toEqual({ kind: "workspace" });
  });

  it("never lasts more than 13 s, and a read that answers later changes nothing", async () => {
    let answerArmed: (view: PaperArmedView) => void = () => undefined;
    const reader = home({
      listArmed: vi.fn(
        () =>
          new Promise<PaperArmedView>((resolve) => {
            answerArmed = resolve;
          }),
      ),
      listOwnedDrafts: vi.fn(() => NEVER),
    });
    // The latest a start can answer and still count: 1 ms before its deadline.
    const lastMomentStart = new Promise<boolean>((resolve) => {
      setTimeout(() => resolve(true), 9_999);
    });
    const result = settled(firstScreenAfterStart(lastMomentStart, Date.now(), reader));

    await vi.advanceTimersByTimeAsync(12_998);
    expect(result.value).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(result.value).toEqual({ kind: "wizard" });
    answerArmed(ARMED);
    await vi.advanceTimersByTimeAsync(0);
    expect(result.value).toEqual({ kind: "wizard" });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("opens the workspace as soon as the paper run shows, while the drafts read is still out", async () => {
    const reader = home({
      listArmed: vi.fn(
        () =>
          new Promise<PaperArmedView>((resolve) => {
            setTimeout(() => resolve(ARMED), 50);
          }),
      ),
      listOwnedDrafts: vi.fn(() => NEVER),
    });
    const result = settled(firstScreenAfterStart(Promise.resolve(true), Date.now(), reader));

    await vi.advanceTimersByTimeAsync(49);
    expect(result.value).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(result.value).toEqual({ kind: "workspace" });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("opens the workspace when one read shows a paper run even though the other fails", async () => {
    const reader = home({
      listArmed: vi.fn(async (): Promise<PaperArmedView> => ({
        schema_version: "1",
        armed: true,
        records: [
          { venue: "kraken", pair: "XXBTZUSD", mode: "paper", pack_id: "p", entries_paused: false },
        ],
      })),
      listOwnedDrafts: vi.fn(async () => {
        throw new Error("drafts list failed: 503");
      }),
    });
    const result = settled(firstScreenAfterStart(Promise.resolve(true), Date.now(), reader));

    await vi.advanceTimersByTimeAsync(0);
    expect(result.value).toEqual({ kind: "workspace" });
  });
});
