/**
 * The win step recaps what is armed on paper, read from paper status for the
 * market the wizard armed: "Dual moving average is armed on paper for BTC/USD
 * on Kraken." It names only what that read confirms: a paper arm of a known
 * starter on the chosen exchange and pair. Anything else, or a failed read,
 * leaves the recap empty. It never states a venue symbol or a performance
 * figure. Open Krellbot stays the primary and Show me around the secondary.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import { FirstRunWizard, writeFirstRunWizardState } from "./FirstRunWizard";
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
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function onWin(
  marketVenue: "kraken" | "coinbase" = "kraken",
  selectedStarterId = "starter-dual-ma-crossover",
): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId: "win",
      selectedStarterId,
      revisionId: "rev-starter-1",
      marketVenue,
    },
    STORAGE,
  );
}

function armed(overrides: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    mode: "paper",
    entries_paused: false,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    ...overrides,
  };
}

function fakePaper(getStatus: PaperClient["getStatus"]): PaperClient {
  return {
    getStatus,
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm: vi.fn(),
  } as PaperClient;
}

function recap(): HTMLElement {
  return screen.getByTestId("first-run-wizard-recap");
}

function surfaceText(): string {
  return screen.getByTestId("first-run-wizard").textContent ?? "";
}

describe("the win step recaps what is paper trading", () => {
  it("names the starter, the market and the exchange that paper status reports armed", async () => {
    onWin("kraken");
    const getStatus = vi.fn().mockResolvedValue(armed());
    render(<FirstRunWizard paperClient={fakePaper(getStatus)} onShowMeAround={vi.fn()} />);

    await waitFor(() =>
      expect(recap().textContent).toBe(
        "Dual moving average is armed on paper for BTC/USD on Kraken.",
      ),
    );
    expect(getStatus).toHaveBeenCalledWith({ venue: "kraken", pair: "XXBTZUSD" });
    expect(recap().getAttribute("role")).toBe("status");
    expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
      "You’re set. Here’s your workspace.",
    );
    expect(surfaceText()).not.toMatch(/XXBTZUSD|P&L|profit|return|\$/i);

    const open = screen.getByTestId("first-run-wizard-primary");
    expect(open.textContent).toBe("Open Krellbot");
    expect(open.className).toContain("kbot-first-run-wizard__primary");
    const around = screen.getByTestId("first-run-wizard-show-me-around");
    expect(around.textContent).toBe("Show me around");
    expect(around.className).toContain("kbot-first-run-wizard__secondary");
  });

  it("names what the read reports, on the exchange the wizard chose", async () => {
    onWin("coinbase", "starter-mean-reversion-band");
    const getStatus = vi.fn().mockResolvedValue(
      armed({ venue: "coinbase", pair: "BTC-USD", pack_id: "starter-range-breakout" }),
    );
    render(<FirstRunWizard paperClient={fakePaper(getStatus)} />);

    await waitFor(() =>
      expect(recap().textContent).toBe(
        "Range breakout is armed on paper for BTC/USD on Coinbase.",
      ),
    );
    expect(getStatus).toHaveBeenCalledWith({ venue: "coinbase", pair: "BTC-USD" });
  });

  it("says when new buys are paused", async () => {
    onWin("kraken");
    const getStatus = vi.fn().mockResolvedValue(armed({ entries_paused: true }));
    render(<FirstRunWizard paperClient={fakePaper(getStatus)} />);

    await waitFor(() =>
      expect(recap().textContent).toBe(
        "Dual moving average is armed on paper for BTC/USD on Kraken, with new buys paused.",
      ),
    );
  });

  it.each([
    ["nothing is armed", armed({ armed: false })],
    ["the arm is not paper", armed({ mode: "live" })],
    ["another exchange is reported", armed({ venue: "coinbase" })],
    ["another pair is reported", armed({ pair: "XETHZUSD" })],
    ["the strategy is not a known starter", armed({ pack_id: "my-own-pack" })],
    ["no strategy is reported", armed({ pack_id: undefined })],
  ])("claims nothing when %s", async (_case, status) => {
    onWin("kraken");
    const getStatus = vi.fn().mockResolvedValue(status);
    render(<FirstRunWizard paperClient={fakePaper(getStatus)} />);

    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(recap().textContent).toBe("");
    expect(surfaceText()).not.toMatch(/paper trading|armed on paper|my-own-pack|XETHZUSD/);
    expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
      "You’re set. Here’s your workspace.",
    );
  });

  it("claims nothing when the read fails", async () => {
    onWin("kraken");
    const getStatus = vi.fn().mockRejectedValue(new Error("paper status failed: 503"));
    render(<FirstRunWizard paperClient={fakePaper(getStatus)} />);

    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(recap().textContent).toBe("");
    expect(screen.getByTestId("first-run-wizard-primary").hasAttribute("disabled")).toBe(false);
  });

  it("reads nothing and shows no recap without a paper client", () => {
    onWin("kraken");
    render(<FirstRunWizard />);
    expect(screen.queryByTestId("first-run-wizard-recap")).toBeNull();
  });
});
