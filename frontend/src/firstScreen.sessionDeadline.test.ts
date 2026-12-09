/**
 * "Connecting…" never outlasts the session start's 10 s deadline: a start,
 * the reading of why it failed and the home read all share it.
 *
 * - A start that never answers: at 10 s the screen is the notice for
 *   Krellbot not answering, and the probe sends nothing (no time is left).
 * - A home read that never answers: at 10 s the wizard, as for a read that
 *   fails. A read still out when the deadline passes never counts.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { firstScreenAfterStart, type FirstScreen, type HomeReader } from "./firstScreen";
import type { PaperArmedView } from "./features/paper/client";

const NEVER = new Promise<never>(() => undefined);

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

  it("gives the home read only what the start left of the deadline", async () => {
    let answerArmed: (view: PaperArmedView) => void = () => undefined;
    const reader = home({
      listArmed: vi.fn(
        () =>
          new Promise<PaperArmedView>((resolve) => {
            answerArmed = resolve;
          }),
      ),
    });
    const slowStart = new Promise<boolean>((resolve) => {
      setTimeout(() => resolve(true), 8_000);
    });
    const result = settled(firstScreenAfterStart(slowStart, Date.now(), reader));

    await vi.advanceTimersByTimeAsync(10_000);
    expect(result.value).toEqual({ kind: "wizard" });
    // A paper run that shows up after the deadline changes nothing.
    answerArmed({
      schema_version: "1",
      armed: true,
      records: [
        { venue: "kraken", pair: "XXBTZUSD", mode: "paper", pack_id: "p", entries_paused: false },
      ],
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(result.value).toEqual({ kind: "wizard" });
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
