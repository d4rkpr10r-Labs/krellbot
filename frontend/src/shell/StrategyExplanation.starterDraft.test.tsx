/**
 * Strategies explains what the Editor shows (M39.40). A picked starter is an
 * unsaved draft, so "What this revision trades" explains that draft instead
 * of reading an empty saved revision as "not readable JSON". Once the draft
 * is saved, it explains the saved revision, as before.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient } from "../features/paper/client";
import type { Pack, StrategyClient } from "../features/strategies/client";
import { fetchStarters, type StarterExample } from "../features/strategies/StarterPicker.client";
import { WorkstationShell } from "./WorkstationShell";

vi.mock("../features/strategies/StarterPicker.client", async (importOriginal) => {
  const original = await importOriginal<typeof import("../features/strategies/StarterPicker.client")>();
  return { ...original, fetchStarters: vi.fn() };
});

const breakoutPack: Pack = {
  schema_version: 1,
  id: "starter-range-breakout",
  version: "1.0.0",
  label: "Range breakout (educational example)",
  author: "krellbot",
  origin: "Shipped starter example. A local copy becomes yours when you save it as a draft.",
  timeframe: "1h",
  indicators: {
    range_top: { fn: "sma", src: "high", len: 20 },
    range_floor: { fn: "sma", src: "low", len: 20 },
  },
  entry: { all: [["close", ">", "range_top"], ["volume", ">", 150]] },
  exit: { any: [["close", "<", "range_floor"], ["volume", "<=", 150]] },
  risk: { max_account_pct: 20, stop: { type: "atr", len: 14, mult: 2.5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};

const breakout: StarterExample = {
  id: "starter-range-breakout",
  label: "Range breakout",
  description: "Educational example.",
  pack: breakoutPack,
};

class VisibleIntersectionObserver {
  callback: IntersectionObserverCallback;
  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
  }
  observe(target: Element): void {
    this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  disconnect(): void {}
  unobserve(): void {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

beforeAll(() => {
  vi.stubGlobal("IntersectionObserver", VisibleIntersectionObserver as unknown as typeof IntersectionObserver);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

beforeEach(() => {
  vi.mocked(fetchStarters).mockReset();
  vi.mocked(fetchStarters).mockResolvedValue({ schema_version: "1", catalogue_version: "1", examples: [breakout] });
});

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
});

function makeStrategyClient(): StrategyClient {
  return {
    create: vi.fn().mockResolvedValue({
      revision_id: "rev-breakout",
      state: "draft",
      pack: breakoutPack,
      errors: [],
      outcome: "created",
    }),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
}

function makePaperClient(): PaperClient {
  return {
    getStatus: vi.fn(async () => ({ schema_version: "1", armed: false })),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

describe("Strategies explains a picked starter", () => {
  it("explains the unsaved starter, then the saved revision", async () => {
    const client = makeStrategyClient();
    render(<WorkstationShell paperClient={makePaperClient()} strategyClient={client} />);
    fireEvent.click(screen.getByRole("button", { name: /strategies/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Use Range breakout" }));

    const explanation = screen.getByTestId("strategy-explanation");
    await waitFor(() => {
      expect(within(explanation).queryByTestId("strategy-explanation-unparsed")).toBeNull();
    });
    expect(within(explanation).getByTestId("strategy-explanation-revision").textContent).toBe(
      "No saved revision yet (showing stored draft content as unsaved)",
    );
    expect(within(explanation).getByTestId("strategy-explanation-metadata").textContent).toContain(
      "Label: Range breakout (educational example)",
    );
    expect(within(explanation).getByTestId("strategy-explanation-entry").textContent).toContain(
      'the close price is greater than the indicator "range_top"',
    );
    expect(within(explanation).getByTestId("strategy-explanation-stop").textContent).toContain(
      "an ATR stop 2.5 × the 14-bar average true range below the entry price",
    );

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => {
      expect(within(explanation).getByTestId("strategy-explanation-revision").textContent).toBe(
        "Saved revision rev-breakout",
      );
    });
    expect(within(explanation).getByTestId("strategy-explanation-markets").textContent).toContain("kraken: SUIUSD");
  });
});
