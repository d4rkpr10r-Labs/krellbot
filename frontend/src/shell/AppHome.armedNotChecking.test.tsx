/**
 * Home says when nothing checks the armed paper run.
 *
 * While paper health says the hourly check is not installed, or installed but
 * not enabled, Home shows "Nothing checks this run automatically yet." with
 * the one action "Turn on the hourly check" under the health sentence, in any
 * health state. A run Home would call Running or Waiting is called "Armed"
 * instead; Paused and Held keep their titles. The health sentence stays what
 * the read says: a run with no check yet is "Armed on paper, not checking
 * automatically.", and a run that has been checked still says so. With the
 * hourly check installed and enabled, or a read that does not report the
 * scheduler, Home keeps Running or Waiting, with no note.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DeploymentRow } from "../features/operations/client";
import type { PaperClient, PaperDailyLossLimit } from "../features/paper/client";
import type { PaperHealth } from "../features/paper/paperHealth";
import { AppHome } from "./AppHome";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ARMED_NOT_CHECKING = "Armed on paper, not checking automatically.";
const WAITING = /^Waiting for the first market check/;
const CHECKED = "Market checked. See the run history for decisions.";
const NOTE = "Nothing checks this run automatically yet.";
const ACTION = "Turn on the hourly check";

const SCHEDULER_OFF = { scheduler_installed: false, scheduler_enabled: false } as const;
const SCHEDULER_NOT_ENABLED = { scheduler_installed: true, scheduler_enabled: false } as const;
const SCHEDULER_ON = { scheduler_installed: true, scheduler_enabled: true } as const;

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
    scheduler_error: false,
    ...SCHEDULER_OFF,
    ...over,
  };
}

function checked(over: Partial<PaperHealth> = {}): PaperHealth {
  return health({ state: "checked", last_check: 1772492400, last_success: 1772492400, ...over });
}

function limitRead(code: string | null): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    mode: "paper",
    daily_loss_limit_pct: code === null ? null : "5",
    limit_amount: code === null ? null : "50",
    code,
    reason: null,
  };
}

function paperClient(read: PaperHealth, limitCode: string | null = null): PaperClient {
  return {
    getStatus: vi.fn(),
    getHealth: vi.fn().mockResolvedValue(read),
    getDailyLossLimit: vi.fn().mockResolvedValue(limitRead(limitCode)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

function renderHome(
  read: PaperHealth,
  { row = deployment(), limitCode = null }: { row?: DeploymentRow; limitCode?: string | null } = {},
): void {
  render(
    <AppHome onNavigate={() => {}} armedPaperRuns={[row]} paperClient={paperClient(read, limitCode)} />,
  );
}

function homeStatus(): HTMLElement {
  return screen.getByTestId("app-home-active-paper");
}

/** The note's one action, a link or a button named "Turn on the hourly check". */
function hourlyCheckAction(note: HTMLElement): HTMLElement {
  const actions = [
    ...within(note).queryAllByRole("link", { name: ACTION }),
    ...within(note).queryAllByRole("button", { name: ACTION }),
  ];
  expect(actions).toHaveLength(1);
  return actions[0]!;
}

/** The note, directly under the health sentence, with its one action. */
function expectNoteUnder(sentence: HTMLElement): void {
  const note = within(homeStatus()).getByTestId("paper-nothing-checks-run");
  expect(note.textContent).toContain(NOTE);
  expect(sentence.nextElementSibling).toBe(note);
  hourlyCheckAction(note);
}

describe("Home's line for an armed paper run nothing checks", () => {
  it.each([
    ["the hourly check is not installed", SCHEDULER_OFF],
    ["the hourly check is installed but not enabled", SCHEDULER_NOT_ENABLED],
  ])("says Armed, not checking automatically, with the hourly check action, when %s", async (_case, scheduler) => {
    renderHome(health(scheduler));

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Armed: Dual moving average");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("armed");
    expect(homeStatus().textContent).not.toMatch(/Waiting/);
    expectNoteUnder(within(homeStatus()).getByText(ARMED_NOT_CHECKING));

    // The way into the run is unchanged.
    expect(screen.getByTestId("app-home-cta-paper").textContent).toBe("Open paper run");
  });

  it("calls a checked run Armed, keeps the check it saw, and shows the hourly check action", async () => {
    renderHome(checked());

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Armed: Dual moving average");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("armed");
    expect(homeStatus().textContent).not.toMatch(/Running|Waiting/);
    expectNoteUnder(within(homeStatus()).getByText(CHECKED));
  });

  it("keeps Paused for a paused run, with the hourly check action", async () => {
    renderHome(health({ state: "paused" }), { row: deployment({ entries_paused: true }) });

    await waitFor(() => {
      expect(within(homeStatus()).getByText("New buys are paused.")).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain("Paused: Dual moving average");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("paused");
    expectNoteUnder(within(homeStatus()).getByText("New buys are paused."));
  });

  it("keeps Held for a run the daily loss limit holds, with the hourly check action", async () => {
    renderHome(checked({ state: "held", held_reason: "daily_loss_limit" }), { limitCode: "daily_loss_limit" });

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Held: Dual moving average");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("held");
    expectNoteUnder(within(homeStatus()).getByText("Market checked. The daily loss limit held a new buy."));
  });
});

describe("Home's line for an armed paper run the hourly check will check", () => {
  it("keeps Waiting and the first-market-check sentence, with no note", async () => {
    renderHome(health(SCHEDULER_ON));

    await waitFor(() => {
      expect(within(homeStatus()).getByText(WAITING)).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain("Waiting: Dual moving average");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("waiting");
    expect(homeStatus().textContent).not.toContain(ARMED_NOT_CHECKING);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("keeps Running for a checked run, with no note", async () => {
    renderHome(checked(SCHEDULER_ON));

    await waitFor(() => {
      expect(within(homeStatus()).getByText(CHECKED)).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain("Running: Dual moving average");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("running");
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it.each([
    ["no check yet", health(), WAITING, "Waiting: Dual moving average"],
    ["a checked run", checked(), CHECKED, "Running: Dual moving average"],
  ])("keeps the title for %s when the read does not report the scheduler", async (_case, base, sentence, title) => {
    const read = { ...base };
    delete read.scheduler_installed;
    delete read.scheduler_enabled;
    delete read.scheduler_error;
    renderHome(read);

    await waitFor(() => {
      expect(within(homeStatus()).getByText(sentence)).toBeTruthy();
    });
    expect(homeStatus().textContent).toContain(title);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });
});
