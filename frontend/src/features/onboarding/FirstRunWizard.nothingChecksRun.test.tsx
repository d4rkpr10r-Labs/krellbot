/**
 * The wizard's last run step says when nothing will check the new paper run
 * (M39.38).
 *
 * The status step ("Waiting for the first market check.") reads paper health
 * for the run it just armed. While the hourly check isn't both installed and
 * enabled it says "Nothing checks this run automatically yet." with one
 * action, "Turn on the hourly check". That action finishes the wizard, so the
 * page it opens (Operations → Scheduler) is the workspace, not the wizard
 * again. It does not start the setup tour.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import { SCHEDULER_SETUP_HREF } from "../operations/schedulerFocus";
import {
  FirstRunWizard,
  readFirstRunWizardState,
  writeFirstRunWizardState,
  type PaperAssumptions,
} from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";
import { isFirstWinCelebrateShown } from "./firstWinCelebratePersistence";
import { readWorkspaceSetupTourState } from "./workspaceSetupTourPersistence";

const NOTE = "Nothing checks this run automatically yet.";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

// jsdom does not navigate: keep a followed link from logging that it can't.
function stopNavigation(event: MouseEvent): void {
  event.preventDefault();
}

beforeEach(() => {
  window.localStorage.clear();
  window.addEventListener("click", stopNavigation);
});

afterEach(() => {
  window.removeEventListener("click", stopNavigation);
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function onStep(stepId: "start_paper" | "status"): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId,
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-starter-1",
      marketVenue: "kraken",
    },
    FIRST_RUN_WIZARD_STORAGE_KEY,
  );
}

function paperStatus(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    mode: "paper",
    entries_paused: false,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    last_check: null,
    last_success: null,
    scheduler_installed: false,
    scheduler_enabled: false,
    scheduler_error: false,
    ...over,
  };
}

function fakePaper(read: PaperHealth): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(paperStatus()),
    getHealth: vi.fn().mockResolvedValue(read),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm: vi.fn(),
  } as PaperClient;
}

const ASSUMPTIONS: PaperAssumptions = {
  fee_model: "taker, per side",
  fee_bps: 40,
  slippage_bps: 5,
  timeframe: "1h",
  stop: { type: "pct", pct: "5" },
  starting_cash: "1000",
  quote: "USD",
};

function renderWizard(read: PaperHealth): PaperClient {
  const paper = fakePaper(read);
  render(
    <FirstRunWizard paperClient={paper} loadPaperAssumptions={vi.fn().mockResolvedValue(ASSUMPTIONS)} />,
  );
  return paper;
}

async function healthRead(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
      "Waiting for the first market check.",
    );
  });
}

describe("the wizard's status step while nothing checks the run", () => {
  it("says so with one action that opens the Scheduler", async () => {
    onStep("status");
    renderWizard(health());
    const note = await screen.findByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    const action = within(note).getByRole("link", { name: "Turn on the hourly check" });
    expect(action.getAttribute("href")).toBe(SCHEDULER_SETUP_HREF);
    expect(within(note).getAllByRole("link")).toHaveLength(1);
    // The step's own way forward is unchanged.
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Looks good");
  });

  it("says so when the hourly check is installed but not enabled", async () => {
    onStep("status");
    renderWizard(health({ scheduler_installed: true, scheduler_enabled: false }));
    expect((await screen.findByTestId("paper-nothing-checks-run")).textContent).toContain(NOTE);
  });

  it("says nothing of it once the hourly check is installed and enabled", async () => {
    onStep("status");
    renderWizard(health({ scheduler_installed: true, scheduler_enabled: true }));
    await healthRead();
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("says nothing of it when no paper run is armed", async () => {
    onStep("status");
    renderWizard({ armed: false });
    await waitFor(() => {
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe("No paper run is active.");
    });
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("says nothing of it before the run is started", async () => {
    onStep("start_paper");
    const paper = renderWizard(health());
    expect(await screen.findByTestId("first-run-wizard-primary")).toBeTruthy();
    expect(paper.getHealth).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("finishes the wizard when followed, so the Scheduler opens in the workspace, without the tour", async () => {
    onStep("status");
    renderWizard(health());
    const note = await screen.findByTestId("paper-nothing-checks-run");
    fireEvent.click(within(note).getByRole("link", { name: "Turn on the hourly check" }));

    const saved = readFirstRunWizardState(FIRST_RUN_WIZARD_STORAGE_KEY);
    expect(saved.status).toBe("completed");
    expect(saved.selectedStarterId).toBe("starter-dual-ma-crossover");
    expect(saved.revisionId).toBe("rev-starter-1");
    expect(saved.marketVenue).toBe("kraken");
    expect(isFirstWinCelebrateShown()).toBe(true);
    expect(readWorkspaceSetupTourState().status).not.toBe("active");
  });
});
