/**
 * Paper health's `held` state (M39.36): a buy the daily loss limit held is a
 * deliberate hold, so the run's health never says it needs attention. A real
 * refusal still does.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { PaperHealthDetails, paperHealthSentence, type PaperHealth } from "./paperHealth";

afterEach(() => {
  cleanup();
});

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "my-sol-breakout",
    state: "held",
    held_reason: "daily_loss_limit",
    failure_code: null,
    last_check: 1772492400,
    last_success: 1772492400,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
    ...over,
  };
}

describe("a held check", () => {
  it("says the daily loss limit held a buy, never that the check needs attention", () => {
    const sentence = paperHealthSentence(health());
    expect(sentence).toBe("Market checked. The daily loss limit held a new buy.");
    expect(sentence).not.toMatch(/needs attention/i);
  });

  it("names a hold without a known reason plainly", () => {
    expect(paperHealthSentence(health({ held_reason: null }))).toBe("Market checked. A new buy was held.");
  });

  it("keeps a real refusal as needing attention", () => {
    expect(paperHealthSentence(health({ state: "refused", held_reason: null }))).toBe(
      "The market check needs attention. Review the run history.",
    );
  });

  it("shows the held sentence in the run health block", () => {
    render(<PaperHealthDetails health={health()} />);
    const block = screen.getByTestId("paper-run-health");
    expect(block.textContent).toContain("The daily loss limit held a new buy.");
    expect(block.textContent).not.toMatch(/needs attention/i);
  });
});
