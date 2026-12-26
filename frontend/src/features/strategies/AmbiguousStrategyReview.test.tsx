/**
 * A review states one value for each term of a strategy (ADR 1117). Text that
 * names a field twice, escaped spellings included, or holds a number that
 * JSON.parse reads as Infinity, gets no review, order size, explained rules or
 * CSV, only words saying why and what to fix. Every finite number still reads
 * as the engine runs it, so no valid strategy loses its review.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import forward from "../paper/forwardPlanExamples.json";
import { spotSummary } from "../paper/RunSummary";
import { riskCapFromPack } from "../run-guided/guidedSteps";
import { explainPack } from "./explainPack";
import {
  NUMBER_TOO_LARGE,
  NUMBER_TOO_LARGE_IN_REVISION,
  NumberTooLarge,
  parsePackTerms,
  REPEATED_FIELD,
  REPEATED_FIELD_IN_REVISION,
  RepeatedField,
} from "./packJson";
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

const SAVED = "rev-saved";
const START_REPEATED = `${REPEATED_FIELD_IN_REVISION} A paper run started from it uses the last value.`;
const START_TOO_LARGE = `${NUMBER_TOO_LARGE_IN_REVISION} A paper run started from it reads that number as infinity.`;

describe("strategy text with two values for one term", () => {
  it.each([
    ["an unsaved cap named twice, once escaped", null, recurring.replace('"cap_quote":', '"cap_quote":"10","cap_\\u0071uote":'), REPEATED_FIELD, START_REPEATED],
    ["a saved basket with two execution blocks", SAVED, basket.replace('"execution":', '"execution":{},"execution":'), REPEATED_FIELD_IN_REVISION, START_REPEATED],
    ["a saved percentage too large to read", SAVED, recurring.replace('"max_account_pct":10', '"max_account_pct":1e650'), NUMBER_TOO_LARGE_IN_REVISION, START_TOO_LARGE],
    ["an unsaved rule against a number too large to read", null, closeAbove("1e400"), NUMBER_TOO_LARGE, START_TOO_LARGE],
    ["an unsaved rule against a negative number too large to read", null, closeAbove("-1e400"), NUMBER_TOO_LARGE, START_TOO_LARGE],
  ] as const)("%s gets no review, size, rules or CSV, only what to fix", (_case, revisionId, bytes, words, startWords) => {
    const rules = explainPack(bytes, revisionId);
    expect(rules.parsed).toBe(false);
    expect(rules.hasUnknowns).toBe(true);
    expect(rules.metadata.label).toBeNull();
    // Before this paper run, where Start reads the saved revision.
    expect(spotSummary(bytes, { venue: "kraken", pair: "SUIUSD" }, "1000")).toEqual({
      market: "Unknown", trigger: "Unknown", size: "Unknown", loss: "Unknown", blocks: startWords,
    });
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

  it("states no risk per buy in a guided run from a saved revision that repeats a field", () => {
    const repeated = recurring.replace('"max_account_pct":10', '"max_account_pct":5,"max_\\u0061ccount_pct":25');
    expect(riskCapFromPack(recurring)).toBe(10);
    expect(riskCapFromPack(repeated)).toBeNull();
    expect(riskCapFromPack(recurring.replace('"execution":', '"execution":{},"execution":'))).toBeNull();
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
