/**
 * The freeze is read only once the loopback session start has settled. A
 * start that failed can be retried later without telling this provider, so
 * the provider keeps polling: once the session is back, the freeze shows
 * without waiting for the window to regain focus.
 */
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

async function settle(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it("reads nothing before the session settles, then keeps polling after a failed start until the session is back", async () => {
  let sessionUp = false;
  const fetch = vi.fn(async (path: string) => {
    if (path !== "/api/v1/operations/entry-freeze") throw new Error("Unexpected route " + path);
    return sessionUp ? Response.json({ engaged: true, generation: 6 }) : Response.json({ code: "session_required" }, { status: 401 });
  });
  vi.stubGlobal("fetch", fetch);
  let settleSession!: (ready: boolean) => void;
  const sessionReady = new Promise<boolean>(resolve => { settleSession = resolve; });
  render(<EntryFreezeProvider sessionReady={sessionReady}><EntryFreezeBanner /></EntryFreezeProvider>);

  await settle(30_000);
  expect(fetch).not.toHaveBeenCalled();

  settleSession(false);
  await settle();
  expect(fetch).not.toHaveBeenCalled();
  await settle(5_000);
  expect(fetch).toHaveBeenCalledTimes(1);
  const banner = screen.getByTestId("entry-freeze-banner");
  expect(within(banner).getByText("Entry freeze status unavailable")).toBeDefined();

  // The wizard retried the session start; no focus event follows.
  sessionUp = true;
  await settle(5_000);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(within(screen.getByTestId("entry-freeze-banner")).getByText("New entries frozen")).toBeDefined();
});
