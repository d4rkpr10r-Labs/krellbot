import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { spotSummary } from "../paper/RunSummary";
import { explainPack } from "./explainPack";
import { StrategyExplanation } from "./StrategyExplanation";
import plans from "./paperPlanExamples.json";

afterEach(cleanup);
const original = JSON.stringify(plans.recurring);

it.each([
  [null, original.replace('"cap_quote":', '"cap_quote":"10","cap_\\u0071uote":')],
  ["saved", JSON.stringify(plans.basket).replace('"execution":','"execution":{},"execution":')],
  ["saved", original.replace('"max_account_pct":10','"max_account_pct":1e650')],
] as const)("withholds an ambiguous review and export for %s", (revisionId, bytes) => {
  const rules = explainPack(bytes, revisionId);
  expect(rules.parsed).toBe(false);
  expect(rules.hasUnknowns).toBe(true);
  expect(rules.metadata.label).toBeNull();
  expect(spotSummary(bytes).size).toBe("Unknown");
  render(<StrategyExplanation bytes={bytes} revisionId={revisionId} />);
  expect(screen.queryByTestId("paper-run-summary")).toBeNull();
  expect(screen.getByTestId("strategy-explanation-unparsed").textContent).toMatch(/repeated fields|finite numbers/);
  expect(screen.getByTestId("strategies-explanation-csv-export").hasAttribute("disabled")).toBe(true);
});

it("removes a prior review immediately and restores only the corrected terms", () => {
  const view = render(<StrategyExplanation bytes={original} revisionId={null} />);
  expect(screen.getByTestId("paper-run-summary").textContent).toContain("60 quote units");
  view.rerender(<StrategyExplanation bytes={original.replace('"60"', '"12","cap_quote":"90"')} revisionId={null} />);
  expect(screen.queryByTestId("paper-run-summary")).toBeNull();
  view.rerender(<StrategyExplanation bytes={original.replace('"60"', '"90"')} revisionId={null} />);
  expect(screen.getByTestId("paper-run-summary").textContent).toContain("90 quote units");
  expect(screen.getByTestId("strategies-explanation-csv-export").hasAttribute("disabled")).toBe(false);
});
