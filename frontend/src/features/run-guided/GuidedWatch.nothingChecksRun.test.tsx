/**
 * Guided watch says when nothing will check the paper run (M39.38).
 *
 * The watch step reads paper health for its market. While the hourly check
 * isn't both installed and enabled, it says "Nothing checks this run
 * automatically yet." with one action that opens Operations → Scheduler.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PaperStatus } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import { SCHEDULER_SETUP_HREF } from "../operations/schedulerFocus";
import { WatchRunFacts } from "./GuidedWatch";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };
const NOTE = "Nothing checks this run automatically yet.";

function status(over: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "my-sol-breakout",
    armed_count: 1,
    ...over,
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
    scheduler_installed: false,
    scheduler_enabled: false,
    scheduler_error: false,
    ...over,
  };
}

function renderWatch(read: PaperHealth): ReturnType<typeof vi.fn> {
  const getHealth = vi.fn(async () => read);
  render(
    <WatchRunFacts
      client={{ getStatus: vi.fn(async () => status()), getHealth }}
      market={MARKET}
      row={null}
      label={null}
      lossLimit={null}
      loadTimeframe={vi.fn().mockResolvedValue("1h")}
      onGone={vi.fn()}
    />,
  );
  return getHealth;
}

async function healthRead(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByTestId("run-guided-watch-last-check").textContent).not.toBe("Reading…");
  });
}

describe("Guided watch while nothing checks the run", () => {
  it("says so with one action that opens the Scheduler, when the hourly check isn't installed", async () => {
    renderWatch(health());
    const note = await screen.findByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    const action = within(note).getByRole("link", { name: "Turn on the hourly check" });
    expect(action.getAttribute("href")).toBe(SCHEDULER_SETUP_HREF);
    expect(within(note).getAllByRole("link")).toHaveLength(1);
  });

  it("says so when the hourly check is installed but not enabled", async () => {
    renderWatch(health({ scheduler_installed: true, scheduler_enabled: false }));
    expect((await screen.findByTestId("paper-nothing-checks-run")).textContent).toContain(NOTE);
  });

  it("says nothing of it once the hourly check is installed and enabled", async () => {
    const getHealth = renderWatch(health({ scheduler_installed: true, scheduler_enabled: true }));
    await healthRead();
    expect(getHealth).toHaveBeenCalledWith(MARKET);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expect(screen.queryByText(NOTE, { exact: false })).toBeNull();
  });

  it("says nothing of it when the market has no paper run armed", async () => {
    renderWatch({ armed: false });
    await healthRead();
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });
});
