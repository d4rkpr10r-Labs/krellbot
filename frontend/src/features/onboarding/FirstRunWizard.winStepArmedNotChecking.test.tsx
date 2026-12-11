/**
 * The wizard never tells a newcomer a run is trading when nothing checks it.
 *
 * The win step's recap comes from paper status for the chosen market plus
 * paper health for that same market. It says the run is armed on paper, and
 * says how it will be checked only when health shows it:
 * - nothing checks the run (the hourly check is not installed, or installed
 *   but not enabled): "..., not checking automatically.", and the step shows
 *   "Nothing checks this run automatically yet." with "Turn on the hourly
 *   check", which finishes the wizard as it does from the status step;
 * - the hourly check is installed and enabled and the run has had no check:
 *   "..., waiting for the first market check.";
 * - anything else, or no health read: only "... is armed on paper for BTC/USD
 *   on <Exchange>.".
 * It never says "is paper trading". The headline and the two actions stay.
 *
 * The status step's sentence follows paper health the same way: "Armed on
 * paper, not checking automatically." while nothing checks the run.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import {
  FirstRunWizard,
  readFirstRunWizardState,
  writeFirstRunWizardState,
  type PaperAssumptions,
} from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";
import { isFirstWinCelebrateShown } from "./firstWinCelebratePersistence";
import { readWorkspaceSetupTourState } from "./workspaceSetupTourPersistence";

const STORAGE = FIRST_RUN_WIZARD_STORAGE_KEY;
const ARMED = "Dual moving average is armed on paper for BTC/USD on Kraken";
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

function onStep(stepId: "status" | "win", marketVenue: "kraken" | "coinbase" = "kraken"): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId,
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-starter-1",
      marketVenue,
    },
    STORAGE,
  );
}

function status(over: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    mode: "paper",
    entries_paused: false,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    ...over,
  };
}

const SCHEDULER_OFF = { scheduler_installed: false, scheduler_enabled: false } as const;
const SCHEDULER_NOT_ENABLED = { scheduler_installed: true, scheduler_enabled: false } as const;
const SCHEDULER_ON = { scheduler_installed: true, scheduler_enabled: true } as const;

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    last_check: null,
    last_success: null,
    scheduler_error: false,
    ...SCHEDULER_OFF,
    ...over,
  };
}

type Fakes = { getStatus: ReturnType<typeof vi.fn>; getHealth?: ReturnType<typeof vi.fn> };

function fakePaper(fakes: Fakes): PaperClient {
  return {
    getStatus: fakes.getStatus,
    ...(fakes.getHealth ? { getHealth: fakes.getHealth } : {}),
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

function renderWizard(fakes: Fakes, onShowMeAround = vi.fn()): void {
  render(
    <FirstRunWizard
      paperClient={fakePaper(fakes)}
      onShowMeAround={onShowMeAround}
      loadPaperAssumptions={vi.fn().mockResolvedValue(ASSUMPTIONS)}
    />,
  );
}

function recap(): HTMLElement {
  return screen.getByTestId("first-run-wizard-recap");
}

function surfaceText(): string {
  return screen.getByTestId("first-run-wizard").textContent ?? "";
}

/** The note's one action, a link or a button named "Turn on the hourly check". */
function hourlyCheckAction(note: HTMLElement): HTMLElement {
  const actions = [
    ...within(note).queryAllByRole("link", { name: "Turn on the hourly check" }),
    ...within(note).queryAllByRole("button", { name: "Turn on the hourly check" }),
  ];
  expect(actions).toHaveLength(1);
  return actions[0]!;
}

async function settled(fakes: Fakes): Promise<void> {
  await waitFor(() => expect(fakes.getStatus).toHaveBeenCalled());
  if (fakes.getHealth) {
    await waitFor(() => expect(fakes.getHealth).toHaveBeenCalled());
  }
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

function expectWinFrame(): void {
  expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
    "You’re set. Here’s your workspace.",
  );
  expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Open Krellbot");
  expect(screen.getByTestId("first-run-wizard-show-me-around").textContent).toBe("Show me around");
  expect(surfaceText()).not.toMatch(/is paper trading/);
}

describe("the win step for a run nothing checks", () => {
  it.each([
    ["the hourly check is not installed", SCHEDULER_OFF],
    ["the hourly check is installed but not enabled", SCHEDULER_NOT_ENABLED],
  ])("says it is armed on paper, not checking automatically, with the Scheduler action, when %s", async (_case, scheduler) => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockResolvedValue(health(scheduler)),
    };
    renderWizard(fakes);

    await waitFor(() => expect(recap().textContent).toBe(`${ARMED}, not checking automatically.`));
    const note = screen.getByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    hourlyCheckAction(note);
    expectWinFrame();
  });

  it("reads paper health for the market the wizard armed", async () => {
    onStep("win", "coinbase");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(
        status({ venue: "coinbase", pair: "BTC-USD", pack_id: "starter-range-breakout" }),
      ),
      getHealth: vi.fn().mockResolvedValue(health({ venue: "coinbase", pair: "BTC-USD" })),
    };
    renderWizard(fakes);

    await waitFor(() =>
      expect(recap().textContent).toBe(
        "Range breakout is armed on paper for BTC/USD on Coinbase, not checking automatically.",
      ),
    );
    expect(fakes.getHealth).toHaveBeenCalledWith({ venue: "coinbase", pair: "BTC-USD" });
  });

  it("adds that new buys are paused", async () => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status({ entries_paused: true })),
      getHealth: vi.fn().mockResolvedValue(health({ state: "paused" })),
    };
    renderWizard(fakes);

    await waitFor(() =>
      expect(recap().textContent).toBe(`${ARMED}, not checking automatically. New buys are paused.`),
    );
    expect(screen.getByTestId("paper-nothing-checks-run")).toBeTruthy();
  });

  it("finishes the wizard when the action is followed, as it does from the status step", async () => {
    onStep("win");
    const onShowMeAround = vi.fn();
    renderWizard(
      {
        getStatus: vi.fn().mockResolvedValue(status()),
        getHealth: vi.fn().mockResolvedValue(health()),
      },
      onShowMeAround,
    );
    const note = await screen.findByTestId("paper-nothing-checks-run");
    fireEvent.click(hourlyCheckAction(note));

    const saved = readFirstRunWizardState(STORAGE);
    expect(saved.status).toBe("completed");
    expect(saved.selectedStarterId).toBe("starter-dual-ma-crossover");
    expect(saved.revisionId).toBe("rev-starter-1");
    expect(saved.marketVenue).toBe("kraken");
    expect(isFirstWinCelebrateShown()).toBe(true);
    expect(readWorkspaceSetupTourState().status).not.toBe("active");
    expect(onShowMeAround).not.toHaveBeenCalled();
  });
});

describe("the win step for a run the hourly check will check", () => {
  it("says it is waiting for the first market check, with no Scheduler action", async () => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockResolvedValue(health(SCHEDULER_ON)),
    };
    renderWizard(fakes);

    await waitFor(() =>
      expect(recap().textContent).toMatch(
        /^Dual moving average is armed on paper for BTC\/USD on Kraken, waiting for the first market check/,
      ),
    );
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expectWinFrame();
  });
});

describe("the win step claims no check without paper health that shows one is coming", () => {
  it("says only that the run is armed on paper without a health read", async () => {
    onStep("win");
    const fakes = { getStatus: vi.fn().mockResolvedValue(status()) };
    renderWizard(fakes);

    await waitFor(() => expect(recap().textContent).toBe(`${ARMED}.`));
    await settled(fakes);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expectWinFrame();
  });

  it("keeps new buys paused in that sentence", async () => {
    onStep("win");
    const fakes = { getStatus: vi.fn().mockResolvedValue(status({ entries_paused: true })) };
    renderWizard(fakes);

    await waitFor(() => expect(recap().textContent).toBe(`${ARMED}, with new buys paused.`));
  });

  it("says only that the run is armed on paper when the health read fails", async () => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockRejectedValue(new Error("paper health failed: 503")),
    };
    renderWizard(fakes);

    await settled(fakes);
    expect(recap().textContent).toBe(`${ARMED}.`);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expectWinFrame();
  });

  it.each([
    ["the read does not report the scheduler", { scheduler_installed: undefined, scheduler_enabled: undefined }],
    ["the run has been checked", { ...SCHEDULER_ON, state: "checked", last_check: 1772492400 }],
    ["the run has a simulated trade", { ...SCHEDULER_ON, state: "filled", last_check: 1772492400 }],
    ["the market data could not be fetched", { ...SCHEDULER_ON, state: "feed_error", last_check: 1772492400 }],
    ["no paper run is reported", { armed: false }],
  ])("says only that the run is armed on paper when %s", async (_case, over) => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockResolvedValue(health(over as Partial<PaperHealth>)),
    };
    renderWizard(fakes);

    await settled(fakes);
    expect(recap().textContent).toBe(`${ARMED}.`);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expect(surfaceText()).not.toMatch(/is paper trading|checked|simulated trade/i);
  });

  it("claims nothing at all when paper status does not show the arm", async () => {
    onStep("win");
    const fakes = {
      getStatus: vi.fn().mockResolvedValue(status({ armed: false })),
      getHealth: vi.fn().mockResolvedValue(health(SCHEDULER_ON)),
    };
    renderWizard(fakes);

    await settled(fakes);
    expect(recap().textContent).toBe("");
  });
});

describe("the status step's sentence follows paper health", () => {
  it("says armed on paper, not checking automatically, while nothing checks the run", async () => {
    onStep("status");
    renderWizard({
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockResolvedValue(health()),
    });

    await waitFor(() =>
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
        "Armed on paper, not checking automatically.",
      ),
    );
    expect(screen.getByTestId("paper-nothing-checks-run").textContent).toContain(NOTE);
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Looks good");
  });

  it("says waiting for the first market check once the hourly check is installed and enabled", async () => {
    onStep("status");
    renderWizard({
      getStatus: vi.fn().mockResolvedValue(status()),
      getHealth: vi.fn().mockResolvedValue(health(SCHEDULER_ON)),
    });

    await waitFor(() =>
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toMatch(
        /^Waiting for the first market check/,
      ),
    );
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });
});
