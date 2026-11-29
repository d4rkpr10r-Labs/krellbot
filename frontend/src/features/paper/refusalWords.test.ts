/**
 * Refusal codes read as Paper status's plain sentence wherever Run shows
 * them, from one module. An unknown code is humanised, never shown as raw
 * snake_case.
 */
import { describe, expect, it } from "vitest";
import { refusalReason, refusalSentence, summaryWithPlainRefusal } from "./refusalWords";

describe("refusal codes in plain words", () => {
  it("says the daily loss limit held new buys, naming the limit when it is known", () => {
    expect(refusalSentence("daily_loss_limit", { limit: "50% of starting cash (500)" })).toBe(
      "New buys held until 00:00 UTC: today's loss reached the limit of 50% of starting cash (500). Exits and stops keep running.",
    );
    expect(refusalSentence("daily_loss_limit")).toBe(
      "New buys held until 00:00 UTC: today's loss reached the limit. Exits and stops keep running.",
    );
  });

  it("says when today's loss can't be worked out, with the reason when it is known", () => {
    expect(refusalSentence("loss_limit_unavailable", { reason: "no starting cash" })).toBe(
      "New buys held: today's loss can't be worked out (no starting cash). Exits and stops keep running.",
    );
    expect(refusalSentence("loss_limit_unavailable")).toBe(
      "New buys held: today's loss can't be worked out. Exits and stops keep running.",
    );
  });

  it("humanises a code it has no words for, never showing snake_case", () => {
    expect(refusalSentence("insufficient_cash")).toBe("Insufficient cash.");
    expect(refusalSentence("store_full")).toBe("Store full.");
    expect(refusalReason("ownership_ambiguous")).toBe("ownership ambiguous");
    for (const code of ["insufficient_cash", "a__b_", "_x"]) {
      expect(refusalSentence(code)).not.toContain("_");
      expect(refusalReason(code)).not.toContain("_");
    }
  });

  it("gives the reason alone for the middle of a line", () => {
    expect(refusalReason("daily_loss_limit")).toBe("today's loss reached the limit");
    expect(refusalReason("loss_limit_unavailable")).toBe("today's loss can't be worked out");
  });

  it("puts a summary's refusal code in plain words and leaves the rest as served", () => {
    expect(
      summaryWithPlainRefusal("15 ticks, last refusal daily_loss_limit", "daily_loss_limit", "sentence"),
    ).toBe(
      "15 ticks, last refusal: New buys held until 00:00 UTC: today's loss reached the limit. Exits and stops keep running.",
    );
    expect(
      summaryWithPlainRefusal("15 ticks, 10 fills, last refusal daily_loss_limit, active", "daily_loss_limit", "reason"),
    ).toBe("15 ticks, 10 fills, last refusal: today's loss reached the limit, active");
    expect(summaryWithPlainRefusal("4 ticks, 1 fill, no refusal, closed", null, "reason")).toBe(
      "4 ticks, 1 fill, no refusal, closed",
    );
    // Only the whole code, as served: a longer code is not split.
    expect(summaryWithPlainRefusal("2 ticks, last refusal store_full_x", "store_full", "reason")).toBe(
      "2 ticks, last refusal store_full_x",
    );
  });
});
