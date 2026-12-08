/**
 * The wizard's scrolling body shows a cue at the edge where more of the
 * step is out of sight, and none when the whole step fits.
 *
 * The card holds one size and the step's content scrolls inside it, so a
 * line can sit below the fold while the actions stay pressable. A fade at
 * the bottom edge says there is more below; one at the top edge says the
 * step has scrolled. Both are decorative and hidden from screen readers.
 * They follow scrolling and any change in size: a viewport resize, Details
 * opening, values arriving.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FirstRunWizard, writeFirstRunWizardState } from "./FirstRunWizard";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";

const STORAGE = FIRST_RUN_WIZARD_STORAGE_KEY;

type Observed = { callback: ResizeObserverCallback; targets: Element[] };
let observers: Observed[] = [];

class RecordingResizeObserver {
  private readonly record: Observed;
  constructor(callback: ResizeObserverCallback) {
    this.record = { callback, targets: [] };
    observers.push(this.record);
  }
  observe(target: Element): void {
    this.record.targets.push(target);
  }
  unobserve(): void {}
  disconnect(): void {
    this.record.targets = [];
  }
}

beforeEach(() => {
  observers = [];
  vi.stubGlobal("ResizeObserver", RecordingResizeObserver);
  window.localStorage.clear();
  writeFirstRunWizardState(
    { status: "active", stepId: "choose", selectedStarterId: null },
    STORAGE,
  );
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function body(): HTMLElement {
  return screen.getByTestId("first-run-wizard-body");
}

function cueBelow(): HTMLElement {
  return screen.getByTestId("first-run-wizard-scroll-cue-below");
}

function cueAbove(): HTMLElement {
  return screen.getByTestId("first-run-wizard-scroll-cue-above");
}

function layOut(
  element: HTMLElement,
  geometry: { scrollTop: number; clientHeight: number; scrollHeight: number },
): void {
  for (const [key, value] of Object.entries(geometry)) {
    Object.defineProperty(element, key, { configurable: true, value });
  }
}

function resize(): void {
  act(() => {
    for (const observer of observers) {
      if (observer.targets.length > 0) {
        observer.callback([], observer as unknown as ResizeObserver);
      }
    }
  });
}

describe("FirstRunWizard scroll cue", () => {
  it("shows no cue while the whole step fits", () => {
    render(<FirstRunWizard />);
    layOut(body(), { scrollTop: 0, clientHeight: 400, scrollHeight: 400 });
    fireEvent.scroll(body());

    expect(cueBelow().hidden).toBe(true);
    expect(cueAbove().hidden).toBe(true);
  });

  it("shows the cue below while more of the step is below the fold, and the cue above once it has scrolled", () => {
    render(<FirstRunWizard />);
    layOut(body(), { scrollTop: 0, clientHeight: 400, scrollHeight: 640 });
    fireEvent.scroll(body());
    expect(cueBelow().hidden).toBe(false);
    expect(cueAbove().hidden).toBe(true);

    layOut(body(), { scrollTop: 120, clientHeight: 400, scrollHeight: 640 });
    fireEvent.scroll(body());
    expect(cueBelow().hidden).toBe(false);
    expect(cueAbove().hidden).toBe(false);

    layOut(body(), { scrollTop: 240, clientHeight: 400, scrollHeight: 640 });
    fireEvent.scroll(body());
    expect(cueBelow().hidden).toBe(true);
    expect(cueAbove().hidden).toBe(false);
  });

  it("follows a change in size without any scrolling", () => {
    render(<FirstRunWizard />);
    expect(observers.some((observer) => observer.targets.includes(body()))).toBe(true);

    layOut(body(), { scrollTop: 0, clientHeight: 400, scrollHeight: 640 });
    resize();
    expect(cueBelow().hidden).toBe(false);

    layOut(body(), { scrollTop: 0, clientHeight: 700, scrollHeight: 640 });
    resize();
    expect(cueBelow().hidden).toBe(true);
    expect(cueAbove().hidden).toBe(true);
  });

  it("keeps both cues out of the accessibility tree and out of the way of the pointer", () => {
    render(<FirstRunWizard />);
    for (const cue of [cueBelow(), cueAbove()]) {
      expect(cue.getAttribute("aria-hidden")).toBe("true");
      expect(cue.textContent).toBe("");
      expect(body().contains(cue)).toBe(false);
    }
  });
});
