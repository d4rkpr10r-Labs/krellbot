/**
 * Tab stays inside the first-run wizard, a modal dialog.
 *
 * Tab from the wizard's last control wraps to its first, and Shift+Tab from
 * its first control, or from the step sentence that takes focus on each
 * step, wraps to its last. Focus that has left the wizard comes back on the
 * next Tab. Between the ends the browser moves focus as usual, and every
 * other key, Escape included, passes through untouched.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient, PaperStatus } from "../paper/client";
import {
  FirstRunWizard,
  writeFirstRunWizardState,
  type PaperAssumptions,
} from "./FirstRunWizard";
import {
  FIRST_RUN_WIZARD_STORAGE_KEY,
  type FirstRunWizardStepId,
} from "./firstRunWizardPersistence";
import { keepTabInside, wizardTabStops } from "./wizardFocusTrap";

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

function openAt(stepId: FirstRunWizardStepId): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId,
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-starter-1",
      marketVenue: "kraken",
    },
    STORAGE,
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

function fakePaper(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(paperStatus()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm: vi.fn(),
  } as PaperClient;
}

function assumptions(): PaperAssumptions {
  return {
    fee_model: "taker, per side",
    fee_bps: 40,
    slippage_bps: 5,
    timeframe: "1h",
    stop: { type: "pct", pct: "5" },
    starting_cash: "1000",
    quote: "USD",
  };
}

/** Press Tab (or Shift+Tab) on the focused element; true when the wizard took the key. */
function pressTab(shift = false): boolean {
  const target = document.activeElement ?? document.body;
  return !fireEvent.keyDown(target, { key: "Tab", code: "Tab", shiftKey: shift });
}

describe("Tab stays inside the first-run wizard", () => {
  it("wraps Tab from the last control to the first and Shift+Tab from the first to the last", () => {
    openAt("choose");
    render(<FirstRunWizard />);
    const first = screen.getByTestId("first-run-wizard-market");
    const last = screen.getByTestId("first-run-wizard-skip");

    last.focus();
    expect(pressTab()).toBe(true);
    expect(document.activeElement).toBe(first);

    expect(pressTab(true)).toBe(true);
    expect(document.activeElement).toBe(last);
  });

  it("wraps Shift+Tab from the step sentence, which takes focus on each step, to the last control", () => {
    // A fresh welcome: Let's go, then Meet Krell, and no Skip setup yet.
    render(<FirstRunWizard />);
    expect(screen.queryByTestId("first-run-wizard-skip")).toBeNull();
    const sentence = screen.getByTestId("first-run-wizard-sentence");
    expect(document.activeElement).toBe(sentence);

    expect(pressTab(true)).toBe(true);
    expect(document.activeElement).toBe(screen.getByTestId("first-run-wizard-meet-krell"));
  });

  it("leaves Tab between the first and last controls to the browser", () => {
    openAt("choose");
    render(<FirstRunWizard />);
    screen.getByTestId("first-run-wizard-use-starter-mean-reversion-band").focus();

    expect(pressTab()).toBe(false);
    expect(pressTab(true)).toBe(false);
  });

  it("brings focus that has left the wizard back to its first control", () => {
    openAt("welcome");
    render(<FirstRunWizard />);
    (document.activeElement as HTMLElement | null)?.blur();
    expect(document.activeElement).toBe(document.body);

    expect(pressTab()).toBe(true);
    expect(document.activeElement).toBe(screen.getByTestId("first-run-wizard-primary"));
  });

  it("counts only enabled controls: with Looks good disabled, Tab and Shift+Tab stay on Details", async () => {
    openAt("status");
    const holdStatus = new Promise<PaperStatus>(() => {});
    const paperClient = { ...fakePaper(), getStatus: vi.fn().mockReturnValue(holdStatus) } as PaperClient;
    render(
      <FirstRunWizard
        paperClient={paperClient}
        loadPaperAssumptions={vi.fn().mockResolvedValue(assumptions())}
      />,
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("first-run-wizard-assumption-fee-value").textContent,
      ).not.toBe("Checking…"),
    );
    // Looks good waits for the status read, so it is disabled here.
    expect(screen.getByTestId("first-run-wizard-primary").hasAttribute("disabled")).toBe(true);
    const summary = screen.getByText("Details", { selector: "summary" });

    summary.focus();
    expect(pressTab()).toBe(true);
    expect(document.activeElement).toBe(summary);
    expect(pressTab(true)).toBe(true);
    expect(document.activeElement).toBe(summary);
  });

  it("lets Escape and every other key through", () => {
    openAt("choose");
    render(<FirstRunWizard />);
    const skip = screen.getByTestId("first-run-wizard-skip");
    skip.focus();

    expect(fireEvent.keyDown(skip, { key: "Escape", code: "Escape" })).toBe(true);
    expect(fireEvent.keyDown(skip, { key: "Enter", code: "Enter" })).toBe(true);
    expect(fireEvent.keyDown(skip, { key: "Tab", code: "Tab", ctrlKey: true })).toBe(true);
    expect(document.activeElement).toBe(skip);
    expect(
      screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step"),
    ).toBe("choose");
  });

  it("stops trapping once the wizard is gone", () => {
    openAt("win");
    const outside = document.createElement("button");
    outside.textContent = "Outside";
    document.body.appendChild(outside);
    try {
      render(<FirstRunWizard />);
      fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
      expect(screen.queryByTestId("first-run-wizard")).toBeNull();
      outside.focus();
      expect(pressTab()).toBe(false);
      expect(document.activeElement).toBe(outside);
    } finally {
      outside.remove();
    }
  });
});

describe("Tab stops inside the wizard", () => {
  function wizardRoot(html: string): HTMLElement {
    const root = document.createElement("div");
    root.innerHTML = html;
    document.body.appendChild(root);
    return root;
  }

  it("skips controls that a disabled fieldset disables, but keeps those in its legend", () => {
    const root = wizardRoot(`
      <button id="first">First</button>
      <fieldset disabled>
        <legend><button id="in-legend">In the legend</button></legend>
        <button id="fenced-button">Fenced button</button>
        <input id="fenced-input" />
        <select id="fenced-select"><option>One</option></select>
        <textarea id="fenced-textarea"></textarea>
      </fieldset>
      <button id="last">Last</button>
    `);
    try {
      expect(wizardTabStops(root).map((stop) => stop.id)).toEqual([
        "first",
        "in-legend",
        "last",
      ]);

      root.querySelector<HTMLElement>("#last")!.focus();
      const tab = new KeyboardEvent("keydown", {
        key: "Tab",
        bubbles: true,
        cancelable: true,
      });
      expect(keepTabInside(root, tab)).toBe(true);
      expect(document.activeElement?.id).toBe("first");
    } finally {
      root.remove();
    }
  });
});
