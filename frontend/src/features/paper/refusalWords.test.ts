/**
 * Refusal codes in plain words, from one module, in two forms: Paper
 * status's present sentence for the live state, and a short reason that
 * holds in any tense wherever the refusal is history (Paper runs, the
 * fleet's Result, the journal). An unknown code is humanised in both forms,
 * never shown as raw snake_case.
 */
import { describe, expect, it } from "vitest";
import {
  HELD_BY_KILL_SWITCH,
  HELD_BY_PAUSE,
  inLine,
  refusalHistory,
  refusalSentence,
  summaryWithPlainRefusal,
} from "./refusalWords";

describe("Paper status's present sentence", () => {
  it("says the daily loss limit holds new buys, naming the limit when it is known", () => {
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
});

describe("the short reason for a refusal that is history", () => {
  it("says what held the buy without claiming it still holds", () => {
    expect(refusalHistory("daily_loss_limit")).toBe("Held: today's loss reached the limit");
    expect(refusalHistory("loss_limit_unavailable")).toBe("Held: the day's loss couldn't be worked out");
    expect(HELD_BY_PAUSE).toBe("Held: new buys were paused");
    expect(HELD_BY_KILL_SWITCH).toBe("Held: the kill switch was engaged");
    for (const code of ["daily_loss_limit", "loss_limit_unavailable"]) {
      expect(refusalHistory(code)).not.toMatch(/until|keep running/i);
    }
  });

  it("reads in the middle of a line with a small first letter", () => {
    expect(inLine(refusalHistory("daily_loss_limit"))).toBe("held: today's loss reached the limit");
    expect(inLine(HELD_BY_PAUSE)).toBe("held: new buys were paused");
  });
});

describe("a code with no plain words yet", () => {
  it("is humanised in both forms, never shown as snake_case", () => {
    expect(refusalSentence("insufficient_cash")).toBe("Insufficient cash.");
    expect(refusalHistory("insufficient_cash")).toBe("Insufficient cash");
    expect(refusalHistory("store_full")).toBe("Store full");
    for (const code of ["insufficient_cash", "a__b_", "_x"]) {
      expect(refusalSentence(code)).not.toContain("_");
      expect(refusalHistory(code)).not.toContain("_");
    }
  });
});

describe("a served summary's refusal code", () => {
  it("reads as the short reason and leaves the rest as served", () => {
    expect(summaryWithPlainRefusal("15 ticks, last refusal daily_loss_limit", "daily_loss_limit")).toBe(
      "15 ticks, last buy held: today's loss reached the limit",
    );
    expect(summaryWithPlainRefusal("15 ticks, 10 fills, last refusal daily_loss_limit, closed", "daily_loss_limit")).toBe(
      "15 ticks, 10 fills, last buy held: today's loss reached the limit, closed",
    );
    expect(summaryWithPlainRefusal("4 ticks, 1 fill, last refusal store_full, closed", "store_full")).toBe(
      "4 ticks, 1 fill, last refusal: store full, closed",
    );
    // A code named like an inherited object key is still just humanised.
    expect(summaryWithPlainRefusal("2 ticks, last refusal constructor", "constructor")).toBe(
      "2 ticks, last refusal: constructor",
    );
    expect(refusalHistory("toString")).toBe("ToString");
    expect(summaryWithPlainRefusal("4 ticks, 1 fill, no refusal, closed", null)).toBe(
      "4 ticks, 1 fill, no refusal, closed",
    );
    // Only the whole code, as served: a longer code is not split.
    expect(summaryWithPlainRefusal("2 ticks, last refusal store_full_x", "store_full")).toBe(
      "2 ticks, last refusal store_full_x",
    );
  });
});
