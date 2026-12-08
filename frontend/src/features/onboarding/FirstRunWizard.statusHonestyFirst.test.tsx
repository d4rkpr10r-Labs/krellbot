/**
 * The status step says that paper results are not evidence of live returns
 * before it states any figure.
 *
 * The step's content scrolls inside the wizard's fixed card, and "Looks
 * good" stays pressable whatever has scrolled. So the honesty line leads
 * the assumptions card, ahead of the figures, their Details and the Next
 * list, where it is on screen before anything else the card says.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import {
  FirstRunWizard,
  WIZARD_PAPER_HONESTY,
  writeFirstRunWizardState,
  type PaperAssumptions,
} from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";

const STORAGE = FIRST_RUN_WIZARD_STORAGE_KEY;

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver =
      ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

beforeEach(() => {
  window.localStorage.clear();
  writeFirstRunWizardState(
    {
      status: "active",
      stepId: "status",
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-starter-1",
      marketVenue: "kraken",
    },
    STORAGE,
  );
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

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

function fakePaper(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(paperStatus()),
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

function comesBefore(first: Element, second: Element): boolean {
  return (
    (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0
  );
}

describe("FirstRunWizard status step leads with the honesty line", () => {
  it("states that paper results are not evidence of live returns before the figures, their Details and Next", async () => {
    render(
      <FirstRunWizard
        paperClient={fakePaper()}
        loadPaperAssumptions={vi.fn().mockResolvedValue(ASSUMPTIONS)}
      />,
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("first-run-wizard-assumption-fee-value").textContent,
      ).toBe("0.40% per trade"),
    );

    const card = screen.getByTestId("first-run-wizard-assumptions");
    const honesty = within(card).getByTestId("first-run-wizard-assumptions-honesty");
    expect(honesty.textContent).toBe(WIZARD_PAPER_HONESTY);
    expect(WIZARD_PAPER_HONESTY).toBe("Paper results are not evidence of live returns.");

    const title = within(card).getByRole("heading", { name: "What this paper run assumes" });
    expect(comesBefore(title, honesty)).toBe(true);
    for (const later of [
      within(card).getByTestId("first-run-wizard-assumption-fee"),
      within(card).getByTestId("first-run-wizard-assumptions-details"),
      within(card).getByTestId("first-run-wizard-next-actions"),
    ]) {
      expect(comesBefore(honesty, later)).toBe(true);
    }
  });

  it("leads with the honesty line while the figures are still being read", () => {
    render(
      <FirstRunWizard
        paperClient={fakePaper()}
        loadPaperAssumptions={() => new Promise<PaperAssumptions>(() => {})}
      />,
    );
    const card = screen.getByTestId("first-run-wizard-assumptions");
    const honesty = within(card).getByTestId("first-run-wizard-assumptions-honesty");
    expect(honesty.textContent).toBe(WIZARD_PAPER_HONESTY);
    expect(
      comesBefore(honesty, within(card).getByTestId("first-run-wizard-assumption-fee")),
    ).toBe(true);
  });
});
