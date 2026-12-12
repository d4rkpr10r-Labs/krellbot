/**
 * Guided Run says when the run's first market check will be.
 *
 * The watch step's "Last market check" fact reads paper health for its
 * market. Before the first check, with the hourly check on, it names the next
 * check as a local time. With the hourly check off it still says the run is
 * waiting and that nothing checks it.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import type { PaperStatus } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import { WatchRunFacts } from "./GuidedWatch";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };
const NEXT = 1796738460;
const WAITING = "Waiting for the first market check.";

function status(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "my-sol-breakout",
    armed_count: 1,
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "my-sol-breakout",
    state: "waiting",
    failure_code: null,
    last_check: null,
    last_success: null,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
    next_check_at: NEXT,
    ...over,
  };
}

function renderWatch(read: PaperHealth): void {
  render(
    <WatchRunFacts
      client={{ getStatus: vi.fn(async () => status()), getHealth: vi.fn(async () => read) }}
      market={MARKET}
      row={null}
      label={null}
      lossLimit={null}
      loadTimeframe={vi.fn().mockResolvedValue("1h")}
      onGone={vi.fn()}
    />,
  );
}

/** The "Last market check" fact's value, once health has been read. */
async function lastCheck(): Promise<string> {
  const value = screen.getByTestId("run-guided-watch-last-check").querySelector("dd")!;
  await waitFor(() => {
    expect(value.textContent).not.toBe("Reading…");
  });
  return value.textContent ?? "";
}

describe("Guided watch before the first market check", () => {
  it("names the next check as a local time", async () => {
    renderWatch(health());
    const clock = plainTimeFromSeconds(NEXT).clock;
    expect(await lastCheck()).toBe(`${WAITING} Next market check around ${clock}.`);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("says only that it waits, and that nothing checks the run, while the hourly check is off", async () => {
    renderWatch(health({ scheduler_installed: false, scheduler_enabled: false, next_check_at: null }));
    expect(await lastCheck()).toBe("Armed on paper, not checking automatically.");
    expect(screen.getByTestId("paper-nothing-checks-run").textContent).toContain(
      "Nothing checks this run automatically yet.",
    );
  });
});
