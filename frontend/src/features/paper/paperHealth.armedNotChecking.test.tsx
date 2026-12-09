/**
 * An armed paper run that nothing checks never reads as waiting for a check.
 *
 * While paper health says the hourly check is not installed, or installed but
 * not enabled, a run with no market check yet is "Armed on paper, not
 * checking automatically." Only with the hourly check installed and enabled,
 * or when the read does not report the scheduler, is it "Waiting for the
 * first market check." Every other state keeps its own sentence.
 */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SCHEDULER_SETUP_HREF } from "../operations/schedulerFocus";
import {
  armedNotChecking,
  PaperHealthDetails,
  paperHealthSentence,
  type PaperHealth,
} from "./paperHealth";

const ARMED_NOT_CHECKING = "Armed on paper, not checking automatically.";
const WAITING = "Waiting for the first market check.";

function waiting(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    last_check: null,
    last_success: null,
    ...over,
  };
}

describe("an armed paper run with no market check yet", () => {
  it.each([
    ["the hourly check is not installed", { scheduler_installed: false, scheduler_enabled: false }],
    ["the hourly check is installed but not enabled", { scheduler_installed: true, scheduler_enabled: false }],
  ])("is armed, not checking automatically, when %s", (_case, scheduler) => {
    const health = waiting(scheduler);
    expect(paperHealthSentence(health)).toBe(ARMED_NOT_CHECKING);
    expect(armedNotChecking(health)).toBe(true);
  });

  it("is waiting for the first market check when the hourly check is installed and enabled", () => {
    const health = waiting({ scheduler_installed: true, scheduler_enabled: true });
    expect(paperHealthSentence(health)).toBe(WAITING);
    expect(armedNotChecking(health)).toBe(false);
  });

  it("is waiting for the first market check when the read does not report the scheduler", () => {
    const health = waiting();
    expect(paperHealthSentence(health)).toBe(WAITING);
    expect(armedNotChecking(health)).toBe(false);
  });

  it("keeps the word paper and claims no check, fill or trade", () => {
    const sentence = paperHealthSentence(waiting({ scheduler_installed: false }));
    expect(sentence).toMatch(/\bpaper\b/);
    expect(sentence).not.toMatch(/checked|trade|fill|bought|sold/i);
  });
});

describe("other states while nothing checks the run keep their own sentence", () => {
  const off = { scheduler_installed: false, scheduler_enabled: false } as const;

  it.each([
    ["paused", "New buys are paused."],
    ["checked", "Market checked. See the run history for decisions."],
    ["filled", "Market checked. A simulated trade was made."],
    ["stale_check", "The last market check is out of date. Check automatic scheduling."],
    ["unavailable", "Paper run status is unavailable."],
  ])("%s", (state, sentence) => {
    const health = waiting({ ...off, state });
    expect(paperHealthSentence(health)).toBe(sentence);
    expect(armedNotChecking(health)).toBe(false);
  });

  it("no paper run", () => {
    expect(paperHealthSentence({ armed: false, ...off })).toBe("No paper run is active.");
    expect(armedNotChecking({ armed: false, ...off })).toBe(false);
  });

  it("no read yet", () => {
    expect(paperHealthSentence(null)).toBe("Checking paper run status…");
    expect(armedNotChecking(null)).toBe(false);
  });
});

describe("the paper status block for an armed run nothing checks", () => {
  it("says it is armed, not checking, with the action that opens the Scheduler", () => {
    render(<PaperHealthDetails health={waiting({ scheduler_installed: false, scheduler_enabled: false })} />);
    const block = screen.getByTestId("paper-run-health");
    expect(within(block).getByText(ARMED_NOT_CHECKING)).toBeTruthy();
    expect(block.textContent).not.toContain(WAITING);
    const note = within(block).getByTestId("paper-nothing-checks-run");
    expect(within(note).getByRole("link", { name: "Turn on the hourly check" }).getAttribute("href")).toBe(
      SCHEDULER_SETUP_HREF,
    );
  });
});
