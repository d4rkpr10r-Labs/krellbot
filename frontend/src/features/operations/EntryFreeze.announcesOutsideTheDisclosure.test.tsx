/**
 * A screen reader hears the freeze from one polite live region that is
 * already in the page before the freeze engages. The region sits outside the
 * "What continues?" disclosure, and the disclosure's summary holds no live
 * region of its own.
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

async function settle(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it("announces each change from one persistent polite region outside the disclosure", async () => {
  const answers: unknown[] = [
    { engaged: false, generation: 1 },
    { engaged: true, generation: 2 },
    { code: "unavailable" },
    { engaged: false, generation: 3 },
  ];
  vi.stubGlobal("fetch", vi.fn(async () => {
    const body = answers.shift();
    return Response.json(body, { status: (body as { code?: string }).code ? 503 : 200 });
  }));
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>);
  await settle();

  const region = screen.getByRole("status");
  expect(region.textContent).toBe("");
  expect(region.getAttribute("aria-live") ?? "polite").toBe("polite");
  expect(screen.queryByTestId("entry-freeze-banner")).toBeNull();

  await settle(5_000);
  const banner = screen.getByTestId("entry-freeze-banner");
  expect(screen.getByRole("status")).toBe(region);
  expect(region.textContent).toBe("New entries frozen");
  expect(region.closest("details")).toBeNull();
  expect(banner.contains(region)).toBe(false);
  const summary = banner.querySelector("summary")!;
  expect(summary.querySelector("[role=status], [role=alert], [aria-live]")).toBeNull();
  expect(summary.textContent).toBe("New entries frozen · What continues?");

  await settle(5_000);
  expect(screen.getByRole("status")).toBe(region);
  expect(region.textContent).toBe("Entry freeze status unavailable");

  await settle(5_000);
  expect(screen.getByRole("status")).toBe(region);
  expect(region.textContent).toBe("");
  expect(screen.queryByTestId("entry-freeze-banner")).toBeNull();
});
