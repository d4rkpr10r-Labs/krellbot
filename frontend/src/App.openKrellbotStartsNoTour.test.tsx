/**
 * Krell is the one guide (M41.1): the first-run wizard's win step opens the
 * workspace with no setup tour. "Open Krellbot" stays the primary action, and
 * the tour is offered only as the secondary "Show me around".
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { writeFirstRunWizardState } from "./features/onboarding/FirstRunWizard";
import { readWorkspaceSetupTourState } from "./features/onboarding/workspaceSetupTourPersistence";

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

vi.mock("./session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "test-csrf",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("unused")),
  redeemReconnectToken: (): Promise<never> => Promise.reject(new Error("unused")),
}));

beforeEach(() => {
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  writeFirstRunWizardState({
    status: "active",
    stepId: "win",
    selectedStarterId: "starter-dual-ma-crossover",
  });
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  vi.restoreAllMocks();
});

describe("the wizard's win step", () => {
  it("keeps Open Krellbot primary and offers the tour as Show me around", () => {
    render(<App />);
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Open Krellbot");
    const showMeAround = screen.getByTestId("first-run-wizard-show-me-around");
    expect(showMeAround.textContent).toBe("Show me around");
    expect(showMeAround.className).toContain("kbot-first-run-wizard__secondary");
  });

  it("opens the workspace with no setup tour from Open Krellbot", () => {
    render(<App />);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));

    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(screen.getByTestId("app-home")).toBeDefined();
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
    expect(readWorkspaceSetupTourState().status).toBe("idle");

    // A reload does not start it either.
    cleanup();
    render(<App />);
    expect(screen.getByTestId("app-home")).toBeDefined();
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
  });

  it("offers Show me around only on the win step", () => {
    writeFirstRunWizardState({ status: "active", stepId: "status", selectedStarterId: "starter-dual-ma-crossover" });
    render(<App />);
    expect(screen.queryByTestId("first-run-wizard-show-me-around")).toBeNull();
  });
});
