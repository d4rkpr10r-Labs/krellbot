/**
 * Skip setup means skip: leaving the first-run wizard that way opens the
 * workspace with no setup tour. The tour stays one click away on Workspace,
 * and the win step's "Show me around" still hands over to it (M41.1).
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
    globalThis.ResizeObserver =
      ResizeObserverStub as unknown as typeof ResizeObserver;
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
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  vi.restoreAllMocks();
});

describe("Skip setup", () => {
  it("opens the workspace without starting the setup tour", () => {
    render(<App />);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    fireEvent.click(screen.getByTestId("first-run-wizard-skip"));

    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(screen.getByTestId("app-home")).toBeDefined();
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
    expect(readWorkspaceSetupTourState().status).toBe("idle");

    // A reload does not bring it back either.
    cleanup();
    render(<App />);
    expect(screen.getByTestId("app-home")).toBeDefined();
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
  });

  it("leaves the tour one click away on Workspace", () => {
    render(<App />);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    fireEvent.click(screen.getByTestId("first-run-wizard-skip"));
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();

    fireEvent.click(screen.getByTestId("workspace-setup-tour-replay"));
    expect(
      screen.getByTestId("workspace-setup-tour").getAttribute("data-setup-step"),
    ).toBe("workspace");
    expect(readWorkspaceSetupTourState().status).toBe("active");
  });
});

describe("Finishing the wizard", () => {
  it("still hands over to the setup tour", () => {
    writeFirstRunWizardState({
      status: "active",
      stepId: "win",
      selectedStarterId: "starter-dual-ma-crossover",
    });
    render(<App />);
    fireEvent.click(screen.getByTestId("first-run-wizard-show-me-around"));

    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(
      screen.getByTestId("workspace-setup-tour").getAttribute("data-setup-step"),
    ).toBe("workspace");
    expect(readWorkspaceSetupTourState().status).toBe("active");
  });
});
