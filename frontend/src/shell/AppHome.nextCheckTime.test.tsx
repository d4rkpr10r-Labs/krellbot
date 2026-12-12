/**
 * Home says when a waiting paper run's first market check will be.
 *
 * Home's paper run line reads paper health for the run. Before the first
 * check, with the hourly check on, it names the next check as a local time;
 * with no next time known it keeps "Waiting for the first market check."
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTimeFromSeconds } from "../components/format/timeFormat";
import type { DeploymentRow } from "../features/operations/client";
import type { PaperClient } from "../features/paper/client";
import type { PaperHealth } from "../features/paper/paperHealth";
import { AppHome } from "./AppHome";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const NEXT = 1796738460;
const WAITING = "Waiting for the first market check.";

function deployment(): DeploymentRow {
  return {
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled_paper_only_release" },
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    held_reason: null,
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

function paperClient(read: PaperHealth): PaperClient {
  return {
    getStatus: vi.fn(),
    getHealth: vi.fn().mockResolvedValue(read),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

function homeStatus(): HTMLElement {
  return screen.getByTestId("app-home-active-paper");
}

describe("Home's paper run line before the first market check", () => {
  it("names the next check as a local time", async () => {
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[deployment()]} paperClient={paperClient(health())} />);
    const clock = plainTimeFromSeconds(NEXT).clock;
    await waitFor(() => {
      expect(homeStatus().textContent).toContain(`${WAITING} Next market check around ${clock}.`);
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("waiting");
  });

  it("keeps saying it waits when no next check is known", async () => {
    render(
      <AppHome
        onNavigate={() => {}}
        armedPaperRuns={[deployment()]}
        paperClient={paperClient(health({ scheduler_installed: false, scheduler_enabled: false, next_check_at: null }))}
      />,
    );
    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Armed on paper, not checking automatically.");
    });
    expect(homeStatus().textContent).not.toContain("Next market check");
  });
});
