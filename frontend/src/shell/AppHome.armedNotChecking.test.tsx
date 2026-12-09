/**
 * Home never shows an armed paper run that nothing checks as waiting.
 *
 * While paper health says the hourly check is not installed, or installed but
 * not enabled, and the run has had no market check, Home's status line reads
 * "Armed: <strategy>", then "Armed on paper, not checking automatically.",
 * and directly under it "Nothing checks this run automatically yet." with the
 * one action "Turn on the hourly check" (Operations → Scheduler). With the
 * hourly check installed and enabled, or a read that does not report the
 * scheduler, Home keeps "Waiting: <strategy>" and "Waiting for the first
 * market check." with no note.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DeploymentRow } from "../features/operations/client";
import { SCHEDULER_SETUP_HREF } from "../features/operations/schedulerFocus";
import type { PaperClient, PaperDailyLossLimit } from "../features/paper/client";
import type { PaperHealth } from "../features/paper/paperHealth";
import { AppHome } from "./AppHome";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ARMED_NOT_CHECKING = "Armed on paper, not checking automatically.";
const WAITING = "Waiting for the first market check.";
const NOTE = "Nothing checks this run automatically yet.";

function deployment(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled_paper_only_release" },
    ...over,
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
    scheduler_installed: false,
    scheduler_enabled: false,
    scheduler_error: false,
    ...over,
  };
}

function noLimit(): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    mode: "paper",
    daily_loss_limit_pct: null,
    limit_amount: null,
    code: null,
    reason: null,
  };
}

function paperClient(read: PaperHealth): PaperClient {
  return {
    getStatus: vi.fn(),
    getHealth: vi.fn().mockResolvedValue(read),
    getDailyLossLimit: vi.fn().mockResolvedValue(noLimit()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

function renderHome(read: PaperHealth): void {
  render(
    <AppHome onNavigate={() => {}} armedPaperRuns={[deployment()]} paperClient={paperClient(read)} />,
  );
}

function homeStatus(): HTMLElement {
  return screen.getByTestId("app-home-active-paper");
}

describe("Home's line for an armed paper run nothing checks", () => {
  it.each([
    ["the hourly check is not installed", { scheduler_installed: false, scheduler_enabled: false }],
    ["the hourly check is installed but not enabled", { scheduler_installed: true, scheduler_enabled: false }],
  ])("says Armed, not checking automatically, with the Scheduler action, when %s", async (_case, scheduler) => {
    renderHome(health(scheduler));

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Armed: Dual moving average");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("armed");
    expect(homeStatus().textContent).not.toMatch(/Waiting/);

    const sentence = within(homeStatus()).getByText(ARMED_NOT_CHECKING);
    const note = within(homeStatus()).getByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    // Directly under the sentence.
    expect(sentence.nextElementSibling).toBe(note);
    const action = within(note).getByRole("link", { name: "Turn on the hourly check" });
    expect(action.getAttribute("href")).toBe(SCHEDULER_SETUP_HREF);
    expect(within(note).getAllByRole("link")).toHaveLength(1);

    // The way into the run is unchanged.
    expect(screen.getByTestId("app-home-cta-paper").textContent).toBe("Open paper run");
  });
});

describe("Home's line for an armed paper run the hourly check will check", () => {
  it("keeps Waiting and the first-market-check sentence, with no note", async () => {
    renderHome(health({ scheduler_installed: true, scheduler_enabled: true }));

    await waitFor(() => {
      expect(within(homeStatus()).getByText(WAITING)).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain("Waiting: Dual moving average");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("waiting");
    expect(homeStatus().textContent).not.toContain(ARMED_NOT_CHECKING);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("keeps Waiting when the read does not report the scheduler", async () => {
    const read = health();
    delete read.scheduler_installed;
    delete read.scheduler_enabled;
    delete read.scheduler_error;
    renderHome(read);

    await waitFor(() => {
      expect(within(homeStatus()).getByText(WAITING)).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain("Waiting: Dual moving average");
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });
});
