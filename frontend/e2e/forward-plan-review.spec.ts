import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav, openTechnicalJson, validateRevision } from "../journeys/helpers/journey-steps";

// The forward grid and basket plans tests/test_forward_plan_review_matches_the_engine.py replays. Nothing is
// started: the review is read beside the saved plan in Strategies, and no paper order is placed.
const examples = JSON.parse(readFileSync(join(REPO_ROOT, "frontend/src/features/paper/forwardPlanExamples.json"), "utf8"));
// Each sentence comes from the claims the engine test proves, so a copy edit changes one place.
const claim = (id: string): string => examples.claims.find((row: { id: string }) => row.id === id).text;
const plans = {
  grid: {
    pack: examples.plans.grid,
    terms: ["Kraken · SUI/USD · 1h (one bar per hour)",
      ...["grid.cash", "grid.levels", "grid.stop", "grid.no_value", "grid.no_short", "account.start"].map(claim)],
  },
  basket: {
    pack: examples.plans.basket,
    terms: ["Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)",
      ...["basket.targets", "basket.rebalance", "basket.stop", "basket.no_value", "basket.no_short"].map(claim)],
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
    for (const id of ["fee", "whole_cash", "account.closes"]) await expect(summary).toContainText(claim(id));
    await expect(summary).not.toContainText("Unknown");
    // The review's size and loss show once: the single-order rows and wording never describe these plans.
    await expect(panel.getByTestId("strategy-explanation-allocation")).toHaveCount(0);
    await expect(panel.getByTestId("strategy-explanation-stop")).toHaveCount(0);
    await expect(panel).not.toContainText(/per entry|signal bar's close|take partial exits|hourly checks/);
    await expect(panel.getByTestId("strategy-explanation-performance")).toHaveText(
      "Research results and performance are not provided by this revision and are not stated here.");
    await expect(panel.getByTestId("spot-contract")).toHaveCount(0);
    expect(await summary.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
