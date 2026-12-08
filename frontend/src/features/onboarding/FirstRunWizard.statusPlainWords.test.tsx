/**
 * The status step says what the paper run assumes in plain words, and keeps
 * the exact values one click away in Details.
 *
 * The fee reads "Fee: 0.40% per trade", computed from the `fee_bps` that
 * `GET /api/v1/paper/assumptions` serves (whole basis points as exact
 * text, never floating point). Decisions are made on "finished hourly price
 * bars", not "closed candles". Details, closed until opened, holds the exact
 * fee in basis points with the fee model, and the exact timeframe.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import {
  FirstRunWizard,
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

function fakePaper(): PaperClient {
  const status: PaperStatus = {
    schema_version: "1",
    armed: true,
    mode: "paper",
    entries_paused: false,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
  };
  return {
    getStatus: vi.fn().mockResolvedValue(status),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm: vi.fn(),
  } as PaperClient;
}

function served(over: Partial<PaperAssumptions> = {}): PaperAssumptions {
  return {
    fee_model: "taker, per side",
    fee_bps: 40,
    slippage_bps: 5,
    timeframe: "1h",
    stop: { type: "pct", pct: "5" },
    starting_cash: "1000",
    quote: "USD",
    ...over,
  };
}

async function renderWith(assumptions: PaperAssumptions): Promise<void> {
  render(
    <FirstRunWizard
      paperClient={fakePaper()}
      loadPaperAssumptions={vi.fn().mockResolvedValue(assumptions)}
    />,
  );
  await waitFor(() =>
    expect(text("first-run-wizard-assumption-fee-value")).not.toBe("Checking…"),
  );
}

function text(testId: string): string {
  return screen.getByTestId(testId).textContent ?? "";
}

describe("the status step says the paper run's assumptions in plain words", () => {
  it.each([
    [40, "0.40% per trade"],
    [37, "0.37% per trade"],
    [5, "0.05% per trade"],
    [0, "0.00% per trade"],
    [100, "1.00% per trade"],
    [1234, "12.34% per trade"],
  ])("states a %i bps fee as %s", async (bps, plain) => {
    await renderWith(served({ fee_bps: bps }));
    const fee = screen.getByTestId("first-run-wizard-assumption-fee");
    expect(within(fee).getByText("Fee").tagName).toBe("DT");
    expect(text("first-run-wizard-assumption-fee-value")).toBe(plain);
    expect(text("first-run-wizard-assumption-fee-value")).not.toMatch(/bps|taker/);
  });

  it("says decisions wait for finished price bars, never closed candles", async () => {
    await renderWith(served({ timeframe: "1h" }));
    expect(text("first-run-wizard-assumption-decisions-value")).toBe(
      "Hourly, on finished hourly price bars only",
    );
    expect(text("first-run-wizard-assumptions")).not.toMatch(/closed candles/);
  });

  it.each([
    ["4h", "Every 4 hours, on finished 4-hour price bars only"],
    ["1d", "Daily, on finished daily price bars only"],
  ])("says decisions on %s bars as %s", async (timeframe, plain) => {
    await renderWith(served({ timeframe }));
    expect(text("first-run-wizard-assumption-decisions-value")).toBe(plain);
  });

  it("keeps the exact fee and timeframe in a closed Details", async () => {
    await renderWith(served({ fee_bps: 40, fee_model: "taker, per side", timeframe: "1h" }));
    const details = screen.getByTestId("first-run-wizard-assumptions-details");
    expect(details.tagName).toBe("DETAILS");
    expect(details.hasAttribute("open")).toBe(false);
    expect(within(details).getByText("Details", { selector: "summary" })).toBeTruthy();
    expect(text("first-run-wizard-assumption-detail-fee-value")).toBe(
      "40 bps · taker, per side",
    );
    expect(text("first-run-wizard-assumption-detail-timeframe-value")).toBe("1h");
  });

  it("keeps the exact fee without a model when none is served", async () => {
    await renderWith(served({ fee_bps: 37, fee_model: null, timeframe: "4h" }));
    expect(text("first-run-wizard-assumption-detail-fee-value")).toBe("37 bps");
    expect(text("first-run-wizard-assumption-detail-timeframe-value")).toBe("4h");
  });

  it("says unavailable in Details for what the backend does not serve", async () => {
    await renderWith(served({ fee_bps: null, timeframe: null }));
    expect(text("first-run-wizard-assumption-fee-value")).toBe("unavailable");
    expect(text("first-run-wizard-assumption-detail-fee-value")).toBe("unavailable");
    expect(text("first-run-wizard-assumption-detail-timeframe-value")).toBe("unavailable");
  });
});
