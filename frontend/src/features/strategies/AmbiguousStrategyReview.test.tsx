/**
 * A review states one value for each term of a strategy (ADR 1117). Text beside
 * the Editor that names a field twice, escaped spellings included, or holds a
 * number that JSON.parse reads as Infinity, gets no review, order size, explained
 * rules or CSV, only words saying why and what to fix. Every finite number still
 * reads as the engine runs it, so no valid strategy loses its review.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import forward from "../paper/forwardPlanExamples.json";
import { spotSummary } from "../paper/RunSummary";
import { explainPack } from "./explainPack";
import { NUMBER_TOO_LARGE, NumberTooLarge, parsePackTerms, REPEATED_FIELD, RepeatedField } from "./packJson";
import { StrategyExplanation } from "./StrategyExplanation";

afterEach(cleanup);

// The recurring plan docs/trading-modes.md shows: 25 every two bars, capped at 60.
const recurring = JSON.stringify({
  ...crossover,
  schema_version: 1.1,
  id: "recurring-review",
  risk: { ...crossover.risk, max_account_pct: 10 },
  execution: {
    entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
    budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" },
  },
});
const basket = JSON.stringify(forward.plans.basket);
/** The starter with its entry rule comparing the close with `number`, written as given. */
const closeAbove = (number: string) =>
  JSON.stringify({ ...crossover, entry: ["close", ">", "__N__"] }).replace('"__N__"', number);

const UNKNOWN = spotSummary("{");

describe("strategy text with two values for one term", () => {
  it.each([
    ["an unsaved cap named twice, once escaped", null, recurring.replace('"cap_quote":', '"cap_quote":"10","cap_\\u0071uote":'), REPEATED_FIELD],
    ["an unsaved basket with two execution blocks", null, basket.replace('"execution":', '"execution":{},"execution":'), REPEATED_FIELD],
    // Save sends 1e650 as null; the Editor then passes its own text on as the saved revision's.
    ["saved text with a percentage too large to read", "rev-saved", recurring.replace('"max_account_pct":10', '"max_account_pct":1e650'), NUMBER_TOO_LARGE],
    ["an unsaved rule against a number too large to read", null, closeAbove("1e400"), NUMBER_TOO_LARGE],
    ["an unsaved rule against a negative number too large to read", null, closeAbove("-1e400"), NUMBER_TOO_LARGE],
  ] as const)("%s gets no review, size, rules or CSV, only what to fix", (_case, revisionId, bytes, words) => {
    const rules = explainPack(bytes, revisionId);
    expect(rules.parsed).toBe(false);
    expect(rules.hasUnknowns).toBe(true);
    expect(rules.metadata.label).toBeNull();
    expect(spotSummary(bytes)).toEqual(UNKNOWN);
    render(<StrategyExplanation bytes={bytes} revisionId={revisionId} />);
    expect(screen.queryByTestId("paper-run-summary")).toBeNull();
    expect(screen.queryByTestId("strategy-explanation-entry")).toBeNull();
    expect(screen.queryByTestId("strategy-explanation-allocation")).toBeNull();
    expect(screen.getByTestId("strategy-explanation-unparsed").textContent).toBe(words);
    expect(screen.getByTestId("strategies-explanation-csv-export").hasAttribute("disabled")).toBe(true);
  });

  it("drops a shown review at once and brings back only the corrected terms", () => {
    const view = render(<StrategyExplanation bytes={recurring} revisionId={null} />);
    expect(screen.getByTestId("paper-run-summary").textContent).toContain("At most 60 quote units");
    view.rerender(<StrategyExplanation bytes={recurring.replace('"60"', '"12","cap_quote":"90"')} revisionId={null} />);
    expect(screen.queryByTestId("paper-run-summary")).toBeNull();
    expect(screen.getByTestId("strategy-explanation-unparsed").textContent).toBe(REPEATED_FIELD);
    view.rerender(<StrategyExplanation bytes={recurring.replace('"60"', '"90"')} revisionId={null} />);
    expect(screen.getByTestId("paper-run-summary").textContent).toContain("At most 90 quote units");
    expect(screen.queryByTestId("strategy-explanation-unparsed")).toBeNull();
    expect(screen.getByTestId("strategies-explanation-csv-export").hasAttribute("disabled")).toBe(false);
  });

  it("names the repeat first when text both repeats a field and holds a number too large to read", () => {
    const both = closeAbove("1e400").replace('"timeframe":', '"timeframe":"4h","timeframe":');
    expect(() => parsePackTerms(both)).toThrow(RepeatedField);
    expect(explainPack(both, null).unstated).toBe("repeated field");
  });
});

describe("numbers a review can state", () => {
  // The engine runs a rule's number as a float64 (pack/evaluate `_operand`), as JSON.parse reads it.
  it.each([
    ["-0", "0"],
    ["1.00000000000000000000001", "1"],
    ["9007199254740993", "9007199254740992"],
    ["100000000000000000000", "100000000000000000000"],
    ["1e308", "1e+308"],
    ["1e-400", "0"],
  ])("keeps the review of a rule against %s", (number, shown) => {
    const bytes = closeAbove(number);
    expect(parsePackTerms(bytes)).toEqual(JSON.parse(bytes));
    const rules = explainPack(bytes, null);
    expect(rules.parsed).toBe(true);
    expect(rules.hasUnknowns).toBe(false);
    expect(spotSummary(bytes).trigger).toBe(`Buy when the close price is greater than ${shown}. Sell when ${
      spotSummary(JSON.stringify(crossover)).trigger.split(" Sell when ")[1]}`);
  });

  it("refuses Infinity at any depth, not just at the top", () => {
    for (const text of ['{"a":[1,[2,{"b":1e999}]]}', "[-1e400]", "1e400"]) {
      expect(() => parsePackTerms(text)).toThrow(NumberTooLarge);
    }
    expect(parsePackTerms('{"a":[1,[2,{"b":1e308}]]}')).toEqual({ a: [1, [2, { b: 1e308 }]] });
  });
});
