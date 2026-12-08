/**
 * The choose step's starter tiles name their action and recommend one.
 *
 * Each tile's button says what it does ("Try Dual moving average") instead
 * of a bare "Use". One tile, Dual moving average, is marked "Recommended for
 * a first run": its button is the step's one primary (filled) pill and the
 * note describes it to a screen reader. The other two are secondary pills.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { StrategyClient } from "../strategies/client";
import {
  CONSUMER_STARTER_CARD_ORDER,
  CONSUMER_STARTER_CARDS,
} from "../strategies/consumerStarterCopy";
import { FirstRunWizard, writeFirstRunWizardState } from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";

const STORAGE = FIRST_RUN_WIZARD_STORAGE_KEY;
const RECOMMENDED = "Recommended for a first run";

beforeEach(() => {
  window.localStorage.clear();
  writeFirstRunWizardState(
    { status: "active", stepId: "choose", selectedStarterId: null },
    STORAGE,
  );
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("the choose step's starter tiles", () => {
  it("name the action on each button", () => {
    render(<FirstRunWizard />);
    for (const id of CONSUMER_STARTER_CARD_ORDER) {
      const title = CONSUMER_STARTER_CARDS[id]!.title;
      const button = screen.getByTestId(`first-run-wizard-use-${id}`);
      expect(button.textContent).toBe(`Try ${title}`);
      expect(screen.getByRole("button", { name: `Try ${title}` })).toBe(button);
    }
    expect(screen.queryByRole("button", { name: /^Use\b/ })).toBeNull();
  });

  it("mark one tile, Dual moving average, as recommended for a first run", () => {
    render(<FirstRunWizard />);
    const notes = screen.getAllByText(RECOMMENDED);
    expect(notes).toHaveLength(1);

    const tile = screen.getByTestId("first-run-wizard-tile-starter-dual-ma-crossover");
    expect(within(tile).getByText(RECOMMENDED)).toBe(notes[0]);
    const button = within(tile).getByRole("button", { name: "Try Dual moving average" });
    const describedBy = button.getAttribute("aria-describedby") ?? "";
    expect(describedBy.length).toBeGreaterThan(0);
    expect(document.getElementById(describedBy)?.textContent).toBe(RECOMMENDED);
  });

  it("give the recommended tile the one primary pill and the others secondary pills", () => {
    const { container } = render(<FirstRunWizard />);
    const primaries = container.querySelectorAll(".kbot-first-run-wizard__primary");
    expect(primaries).toHaveLength(1);
    expect(primaries[0]).toBe(
      screen.getByTestId("first-run-wizard-use-starter-dual-ma-crossover"),
    );
    for (const id of ["starter-mean-reversion-band", "starter-range-breakout"]) {
      const button = screen.getByTestId(`first-run-wizard-use-${id}`);
      expect(button.className).toContain("kbot-first-run-wizard__secondary");
      expect(button.getAttribute("aria-describedby")).toBeNull();
    }
  });

  it("show Saving… on the pressed tile while its starter saves", async () => {
    const pending = new Promise<never>(() => {});
    const strategyClient = {
      create: vi.fn().mockReturnValue(pending),
      edit: vi.fn(),
      validate: vi.fn(),
      arm: vi.fn(),
    } as unknown as StrategyClient;
    render(
      <FirstRunWizard
        strategyClient={strategyClient}
        loadStarters={() => pending}
      />,
    );
    fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-range-breakout"));
    await waitFor(() =>
      expect(
        screen.getByTestId("first-run-wizard-use-starter-range-breakout").textContent,
      ).toBe("Saving…"),
    );
    expect(
      screen.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").textContent,
    ).toBe("Try Dual moving average");
  });
});
