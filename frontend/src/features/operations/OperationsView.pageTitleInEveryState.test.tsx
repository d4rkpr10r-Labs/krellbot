/**
 * Operations keeps its page title while its first read is on its way and
 * after that read fails: one level-1 "Operations" heading, first on the page,
 * from the shared page header (docs/design-system.md, "Amendment
 * 2026-11-30"; contract KRELL-SIGNAL-20261010).
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import type { OperationsClient, OperationsViewModel } from "./client";

function clientReading(read: () => Promise<OperationsViewModel>): OperationsClient {
  const noCommand = async (): Promise<never> => {
    throw new Error("a page title must not send commands");
  };
  return {
    getOperations: read,
    promote: noCommand,
    pauseEntries: noCommand,
    resumeEntries: noCommand,
    engageKill: noCommand,
    releaseKill: noCommand,
    ackAlert: noCommand,
  };
}

/** The page's one h1 is "Operations", it is the first heading, and it sits in the page header. */
function expectOperationsTitle(): void {
  const title = screen.getByRole("heading", { level: 1, name: "Operations" });
  expect(document.querySelectorAll("h1")).toHaveLength(1);
  expect(document.querySelector("h1, h2, h3, h4, h5, h6")).toBe(title);
  expect(title.closest(".kbot-shell__pagehead")).not.toBeNull();
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Operations' page title", () => {
  it("shows while the first read is on its way", async () => {
    render(<OperationsView client={clientReading(() => new Promise(() => undefined))} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole("status").textContent).toBe("Loading operations…");
    expectOperationsTitle();
  });

  it("stays when the first read fails", async () => {
    render(
      <OperationsView client={clientReading(() => Promise.reject(new Error("local read failed")))} />,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole("alert").textContent).toContain("Failed to load operations view:");
    expectOperationsTitle();
  });
});
