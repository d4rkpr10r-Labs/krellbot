import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav, openTechnicalJson, validateRevision } from "../journeys/helpers/journey-steps";

// The forward grid and basket plans tests/test_forward_plan_review_matches_the_engine.py replays. Nothing is
// started: the review is read beside the saved plan in Strategies, and no paper order is placed.
const examples = JSON.parse(readFileSync(join(REPO_ROOT, "frontend/src/features/paper/forwardPlanExamples.json"), "utf8"));
const plans = {
  grid: {
    pack: examples.plans.grid,
    size: "The grid's cash is 20% of the cash the account starts with, split across the levels by weight.",
    terms: [
      "Kraken · SUI/USD · 1h (one bar per hour)",
      "Buy → target (share): 10 → 12 (50%), 8 → 10 (50%).",
      "Each level's stop is set once, when it buys: 30% below its buy price.",
      "After any other bar nothing buys and the exit rule cannot sell, but stops and targets still sell.",
      "The bars you start it with never buy",
    ],
  },
  basket: {
    pack: examples.plans.basket,
    size: "One cash balance for every market. Targets: 50% BTC, 30% ETH and 20% USD.",
    terms: [
      "Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)",
      "Targets: 50% BTC, 30% ETH and 20% USD.",
      "more than 0.05 percentage points from its target",
      "Each asset's stop sits 20% below the highest price paid for it",
      "After any other bar nothing rebalances and the exit rule cannot sell, but stops still sell.",
    ],
  },
};

for (const [name, plan] of Object.entries(plans)) {
  test(`Strategies states the forward ${name}'s market, fills, size and stop beside the saved plan on a phone`, async ({ journey }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    await page.getByRole("button", { name: "Create new owned strategy", exact: true }).click();
    await (await openTechnicalJson(page)).fill(JSON.stringify(plan.pack));
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("editor-revision-id")).toBeVisible();
    await validateRevision(page, "validated");
    const panel = page.getByTestId("strategy-explanation");
    const summary = panel.getByTestId("paper-run-summary");
    for (const term of plan.terms) await expect(summary).toContainText(term);
    await expect(summary).toContainText("Each buy and sale pays the fee rate set when the account starts.");
    await expect(summary).toContainText("A closed bar counts only when every indicator in the rules has a value on it.");
    await expect(summary).toContainText("cannot go short.");
    await expect(summary).not.toContainText("Unknown");
    // The single-order wording and the scheduled venue costs never describe these plans.
    await expect(panel.getByTestId("strategy-explanation-allocation")).toContainText(plan.size);
    await expect(panel).not.toContainText(/per entry|signal bar's close|take partial exits|hourly checks/);
    await expect(panel.getByTestId("strategy-explanation-performance")).toContainText(
      "Its only cost is the fee rate set when an account starts.");
    await expect(panel.getByTestId("spot-contract")).toHaveCount(0);
    expect(await summary.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
