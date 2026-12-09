/**
 * The wizard's message after a session retry fails (KRELL-SIGNAL-20261010).
 *
 * - While a retry can work (an unused bootstrap token is on offer, or
 *   Krellbot is not answering yet), it keeps "Press <control> again to
 *   retry".
 * - When this browser has no session on offer, pressing again cannot work:
 *   it says to quit Krellbot first (Ctrl+C in its window, or close that
 *   window), then start it again and use the page it opens or the address it
 *   prints, and says strategies and paper runs are kept. It never offers the
 *   retry, never says "on this computer" and never promises a new tab.
 * - The message sits in the actions row pinned to the card's foot, so it is
 *   on screen without scrolling, and nothing is saved or armed.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { LoopbackSessionProbe } from "../../loopbackSession";
import type { PaperClient } from "../paper/client";
import type { StrategyClient } from "../strategies/client";
import {
  CONSUMER_STARTER_CARDS,
  CONSUMER_STARTER_CARD_ORDER,
} from "../strategies/consumerStarterCopy";
import type { StarterCatalogue, StarterExample } from "../strategies/StarterPicker.client";
import { FirstRunWizard, readFirstRunWizardState, writeFirstRunWizardState } from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";

const STORAGE = FIRST_RUN_WIZARD_STORAGE_KEY;
const SESSION_LOST =
  "This browser is no longer connected to Krellbot. Quit Krellbot first: press Ctrl+C in the window " +
  "where it is running, or close that window. Then start Krellbot again and use the page it opens or " +
  "the address it prints. Your strategies and paper runs are kept.";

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

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function catalogue(): StarterCatalogue {
  const examples: StarterExample[] = CONSUMER_STARTER_CARD_ORDER.map((id) => ({
    id,
    label: CONSUMER_STARTER_CARDS[id]!.title,
    description: "Educational example.",
    pack: { schema_version: 1, id, label: id, timeframe: "1h" },
  }));
  return { schema_version: "1", catalogue_version: "1", examples };
}

function fakeStrategy(): StrategyClient {
  return {
    create: vi.fn(),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
}

function fakePaper(): PaperClient {
  return {
    getStatus: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([]),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm: vi.fn(),
  } as PaperClient;
}

function renderWithFailedSession(
  stepId: "choose" | "start_paper",
  probe: LoopbackSessionProbe | null,
) {
  writeFirstRunWizardState(
    stepId === "choose"
      ? { status: "active", stepId, selectedStarterId: null }
      : {
          status: "active",
          stepId,
          selectedStarterId: "starter-dual-ma-crossover",
          revisionId: "rev-1",
          marketVenue: "kraken",
        },
    STORAGE,
  );
  const strategyClient = fakeStrategy();
  const paperClient = fakePaper();
  const retrySession = vi.fn<() => Promise<boolean>>().mockResolvedValue(false);
  const classifySessionFailure = vi
    .fn<(startedAt: number) => Promise<LoopbackSessionProbe | null>>()
    .mockResolvedValue(probe);
  render(
    <FirstRunWizard
      strategyClient={strategyClient}
      paperClient={paperClient}
      loadStarters={async () => catalogue()}
      sessionReady={Promise.resolve(false)}
      retrySession={retrySession}
      classifySessionFailure={classifySessionFailure}
    />,
  );
  return { strategyClient, paperClient, retrySession, classifySessionFailure };
}

describe("the wizard after a session retry fails with no session on offer", () => {
  it("says to quit Krellbot and start it again on the choose step, instead of pressing again", async () => {
    const { strategyClient, retrySession, classifySessionFailure } = renderWithFailedSession(
      "choose",
      "no_session",
    );
    const started = Date.now();
    fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-mean-reversion-band"));

    const alert = await screen.findByTestId("first-run-wizard-choose-error");
    expect(alert.textContent).toBe(`Could not save that strategy: ${SESSION_LOST}`);
    expect(alert.textContent).not.toMatch(/again to retry/i);
    expect(alert.textContent).not.toMatch(/on this computer|new tab/i);
    expect(alert.getAttribute("role")).toBe("alert");
    expect(screen.getByTestId("first-run-wizard-actions").contains(alert)).toBe(true);
    expect(retrySession).toHaveBeenCalledTimes(1);
    expect(classifySessionFailure).toHaveBeenCalledTimes(1);
    expect(classifySessionFailure.mock.calls[0]![0]).toBeGreaterThanOrEqual(started);
    expect(strategyClient.create).not.toHaveBeenCalled();
    expect(readFirstRunWizardState(STORAGE)).toMatchObject({ status: "active", stepId: "choose" });
  });

  it("says to quit Krellbot and start it again on Start paper run, and arms nothing", async () => {
    const { paperClient } = renderWithFailedSession("start_paper", "no_session");
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));

    const alert = await screen.findByTestId("first-run-wizard-arm-error");
    expect(alert.textContent).toBe(SESSION_LOST);
    expect(screen.getByTestId("first-run-wizard-actions").contains(alert)).toBe(true);
    expect(paperClient.arm).not.toHaveBeenCalled();
    expect(readFirstRunWizardState(STORAGE)).toMatchObject({
      status: "active",
      stepId: "start_paper",
      revisionId: "rev-1",
    });
  });
});

describe("the wizard after a session retry fails while a retry can work", () => {
  it.each<[string, LoopbackSessionProbe | null]>([
    ["an unused bootstrap token is on offer", "retryable"],
    ["Krellbot is not answering yet", "unreachable"],
    ["there is no answer to why", null],
  ])("keeps Press … again to retry when %s", async (_label, probe) => {
    renderWithFailedSession("choose", probe);
    fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-mean-reversion-band"));

    const alert = await screen.findByTestId("first-run-wizard-choose-error");
    expect(alert.textContent).toBe(
      "Could not save that strategy: The local workstation session is unavailable. Press Try Mean reversion again to retry.",
    );
    expect(screen.getByTestId("first-run-wizard-actions").contains(alert)).toBe(true);
  });
});
