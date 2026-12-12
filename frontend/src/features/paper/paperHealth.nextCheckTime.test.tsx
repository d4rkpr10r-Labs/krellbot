/**
 * Before its first market check, a paper run says when that check will be.
 *
 * Paper health serves `next_check_at` (unix seconds) from the installed
 * scheduler's cadence, or null when nothing would check the run. While the
 * run waits for its first check and a next time is known, the sentence every
 * screen shows adds it as the person's own local time: "Waiting for the
 * first market check. Next market check around 2:01 PM." With no next time,
 * the sentence stays "Waiting for the first market check." It never names a
 * next check while it says nothing checks the run.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import {
  NOTHING_CHECKS_RUN,
  PaperHealthDetails,
  nextCheckText,
  paperHealthSentence,
  type PaperHealth,
} from "./paperHealth";

afterEach(() => {
  cleanup();
});

// 2026-12-08 14:01:00 UTC: minute 1 of the hour, when the OS units fire.
const NEXT = 1796738460;
const WAITING = "Waiting for the first market check.";

function waiting(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    state: "waiting",
    last_check: null,
    last_success: null,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
    next_check_at: NEXT,
    ...over,
  };
}

describe("nextCheckText", () => {
  it("says the next check as a local clock time", () => {
    expect(nextCheckText(waiting(), { timeZone: "UTC" })).toBe("Next market check around 2:01 PM.");
    expect(nextCheckText(waiting(), { timeZone: "Asia/Kolkata" })).toBe("Next market check around 7:31 PM.");
  });

  it("says nothing when the engine names no next check", () => {
    expect(nextCheckText(waiting({ next_check_at: null }))).toBeNull();
    expect(nextCheckText(waiting({ next_check_at: undefined }))).toBeNull();
    expect(nextCheckText(waiting({ next_check_at: 0 }))).toBeNull();
    expect(nextCheckText(waiting({ next_check_at: Number.NaN }))).toBeNull();
    expect(nextCheckText(waiting({ next_check_at: "1796738460" as unknown as number }))).toBeNull();
    expect(nextCheckText(null)).toBeNull();
    expect(nextCheckText({ armed: false, next_check_at: NEXT } as PaperHealth)).toBeNull();
  });

  it("never names a next check while nothing checks the run", () => {
    expect(nextCheckText(waiting({ scheduler_installed: false }))).toBeNull();
    expect(nextCheckText(waiting({ scheduler_enabled: false }))).toBeNull();
  });
});

describe("paperHealthSentence before the first market check", () => {
  it("adds when the first check will be", () => {
    const clock = plainTimeFromSeconds(NEXT).clock;
    expect(paperHealthSentence(waiting())).toBe(`${WAITING} Next market check around ${clock}.`);
  });

  it("stays as it was when no next time is known", () => {
    expect(paperHealthSentence(waiting({ next_check_at: null }))).toBe(WAITING);
    expect(paperHealthSentence({ armed: true, state: "waiting" })).toBe(WAITING);
    expect(paperHealthSentence(waiting({ scheduler_installed: false, scheduler_enabled: false }))).toBe("Armed on paper, not checking automatically.");
  });

  it("leaves every other state's sentence as it was", () => {
    expect(paperHealthSentence(waiting({ state: "checked" }))).toBe("Market checked. See the run history for decisions.");
    expect(paperHealthSentence(waiting({ state: "paused" }))).toBe("New buys are paused.");
  });
});

describe("PaperHealthDetails (Advanced) before the first market check", () => {
  it("says when the first check will be, and nothing about nothing checking it", () => {
    render(<PaperHealthDetails health={waiting()} />);
    const block = screen.getByTestId("paper-run-health");
    const clock = plainTimeFromSeconds(NEXT).clock;
    expect(within(block).getByText(`${WAITING} Next market check around ${clock}.`)).toBeTruthy();
    expect(within(block).queryByText(new RegExp(NOTHING_CHECKS_RUN))).toBeNull();
  });

  it("keeps saying nothing checks the run when the hourly check is off", () => {
    render(<PaperHealthDetails health={waiting({ scheduler_installed: false, scheduler_enabled: false, next_check_at: null })} />);
    const block = screen.getByTestId("paper-run-health");
    expect(within(block).getByText("Armed on paper, not checking automatically.")).toBeTruthy();
    expect(within(block).getByTestId("paper-nothing-checks-run").textContent).toContain(NOTHING_CHECKS_RUN);
  });
});
