/**
 * Paper status says when nothing will check an armed paper run (M39.38).
 *
 * Paper health carries `scheduler_installed` and `scheduler_enabled`. While a
 * paper run is armed and the hourly check isn't both installed and enabled,
 * the health block says "Nothing checks this run automatically yet." with one
 * action, "Turn on the hourly check", which opens Operations → Scheduler. In
 * that case "Review automatic checks" lands on the Scheduler too; for any
 * other cause it keeps opening Operations.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { SCHEDULER_SETUP_HREF } from "../operations/schedulerFocus";
import {
  NOTHING_CHECKS_RUN,
  PaperHealthDetails,
  nothingChecksRun,
  type PaperHealth,
} from "./paperHealth";

afterEach(() => {
  cleanup();
});

function armed(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    state: "waiting",
    scheduler_installed: false,
    scheduler_enabled: false,
    scheduler_error: false,
    ...over,
  };
}

describe("nothingChecksRun", () => {
  it("is true for an armed run while the hourly check is not installed, or installed but off", () => {
    expect(nothingChecksRun(armed())).toBe(true);
    expect(nothingChecksRun(armed({ scheduler_installed: true, scheduler_enabled: false }))).toBe(true);
  });

  it("is false once the hourly check is installed and enabled", () => {
    expect(nothingChecksRun(armed({ scheduler_installed: true, scheduler_enabled: true }))).toBe(false);
  });

  it("is false with no paper run armed, or before health is read", () => {
    expect(nothingChecksRun({ armed: false })).toBe(false);
    expect(nothingChecksRun(null)).toBe(false);
  });

  it("is false when the health read does not say (a failed read)", () => {
    expect(nothingChecksRun({ armed: true, state: "unavailable" })).toBe(false);
  });
});

describe("PaperHealthDetails", () => {
  it("says nothing checks the run, with one action that opens the Scheduler", () => {
    render(<PaperHealthDetails health={armed()} />);
    const block = screen.getByTestId("paper-run-health");
    const note = within(block).getByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTHING_CHECKS_RUN);
    expect(NOTHING_CHECKS_RUN).toBe("Nothing checks this run automatically yet.");
    const action = within(note).getByRole("link", { name: "Turn on the hourly check" });
    expect(action.getAttribute("href")).toBe(SCHEDULER_SETUP_HREF);
    expect(within(note).getAllByRole("link")).toHaveLength(1);
  });

  it("says it while the hourly check is installed but not enabled", () => {
    render(<PaperHealthDetails health={armed({ scheduler_installed: true, scheduler_enabled: false })} />);
    expect(screen.getByTestId("paper-nothing-checks-run").textContent).toContain(NOTHING_CHECKS_RUN);
  });

  it("says nothing of it once the hourly check is installed and enabled", () => {
    render(<PaperHealthDetails health={armed({ scheduler_installed: true, scheduler_enabled: true })} />);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expect(screen.queryByText(NOTHING_CHECKS_RUN)).toBeNull();
  });

  it("says nothing of it when no paper run is armed", () => {
    render(<PaperHealthDetails health={{ armed: false }} />);
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("sends Review automatic checks to the Scheduler when the hourly check is missing", () => {
    render(<PaperHealthDetails health={armed({ scheduler_installed: true, scheduler_enabled: false })} />);
    expect(screen.getByRole("link", { name: "Review automatic checks" }).getAttribute("href")).toBe(
      SCHEDULER_SETUP_HREF,
    );
  });

  it("keeps Review automatic checks on Operations for a scheduler error", () => {
    render(
      <PaperHealthDetails
        health={armed({ scheduler_installed: true, scheduler_enabled: true, scheduler_error: true })}
      />,
    );
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expect(screen.getByRole("link", { name: "Review automatic checks" }).getAttribute("href")).toBe(
      "/?view=operations",
    );
  });
});
