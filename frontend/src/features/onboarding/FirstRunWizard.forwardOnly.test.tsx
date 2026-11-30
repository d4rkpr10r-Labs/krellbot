/**
 * Once the paper run has started, the first-run wizard offers only the way
 * forward: no Skip setup on the status step or the last step. Before the
 * paper run starts, Skip setup stays a quiet way out.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  FirstRunWizard,
  FIRST_RUN_WIZARD_STORAGE_KEY,
  writeFirstRunWizardState,
} from "./FirstRunWizard";
import type { FirstRunWizardStepId } from "./firstRunWizardPersistence";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

function openAt(stepId: FirstRunWizardStepId): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId,
      selectedStarterId: "starter-dual-ma-crossover",
    },
    FIRST_RUN_WIZARD_STORAGE_KEY,
  );
  render(<FirstRunWizard />);
  expect(
    screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step"),
  ).toBe(stepId);
}

describe("the first-run wizard after the paper run starts", () => {
  it("offers only Looks good on the status step", () => {
    openAt("status");
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe(
      "Looks good",
    );
    expect(screen.queryByTestId("first-run-wizard-skip")).toBeNull();
    expect(screen.queryByRole("button", { name: "Skip setup" })).toBeNull();
  });

  it("offers only Open Krellbot on the last step", () => {
    openAt("win");
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe(
      "Open Krellbot",
    );
    expect(screen.queryByTestId("first-run-wizard-skip")).toBeNull();
    expect(screen.queryByRole("button", { name: "Skip setup" })).toBeNull();
  });

  it("drops Skip setup as soon as Start paper run moves on", () => {
    openAt("start_paper");
    expect(screen.getByTestId("first-run-wizard-skip").textContent).toBe(
      "Skip setup",
    );
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    expect(
      screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step"),
    ).toBe("status");
    expect(screen.queryByTestId("first-run-wizard-skip")).toBeNull();
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    expect(
      screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step"),
    ).toBe("win");
    expect(screen.queryByTestId("first-run-wizard-skip")).toBeNull();
  });
});

describe("the first-run wizard before the paper run starts", () => {
  it("keeps Skip setup on the choose and start steps", () => {
    openAt("choose");
    expect(screen.getByTestId("first-run-wizard-skip").textContent).toBe(
      "Skip setup",
    );
    cleanup();
    openAt("start_paper");
    expect(screen.getByTestId("first-run-wizard-skip").textContent).toBe(
      "Skip setup",
    );
  });
});
