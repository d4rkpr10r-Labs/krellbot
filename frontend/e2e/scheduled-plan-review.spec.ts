import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav, openTechnicalJson, validateRevision } from "../journeys/helpers/journey-steps";

// The three scheduled plans docs/trading-modes.md shows, on the shipped crossover starter's rules.
// Nothing is started: the review is read before Start, and no paper order is placed.
const starter = JSON.parse(readFileSync(join(REPO_ROOT, "src/krellbot/packs/examples/starter-dual-ma-crossover.json"), "utf8"));
const market = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };
const plans = {
  recurring: {
    execution: { entries: [market], budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" } },
    terms: ["Up to 25 quote units a buy, fees included.", "With 1000, the cap is 60: 3 buys at most: 25, 25, then 10."],
  },
  scaled: {
    execution: {
      entries: [{ ...market, weight_bps: 4000 }, { ...market, time_in_force: "fok", weight_bps: 6000 }],
      budget_schedule: { every_bars: 2, installment_quote: "100", cap_quote: "100" },
      take_profits: [{ gain_bps: 500, weight_bps: 3000 }, { gain_bps: 1000, weight_bps: 7000 }],
      trailing_stop_bps: 200,
    },
    terms: ["Sells 30% at 5% and 70% at 10% above the average buy price.", "the cap is 100: 40, then 60 while the position stays open."],
  },
  timed: {
    execution: {
      entries: [{ order_type: "limit", limit_price: "10", time_in_force: "gtd", timeout_bars: 2, weight_bps: 10000 }],
      limit_model: "close_confirmed_v1",
      time_exit_bars: 6,
      budget_schedule: { every_bars: 5, installment_quote: "25", cap_quote: "100" },
    },
    terms: ["a limit at 10 that can fill on that bar or the next 2 bars", "sold 6 bars after its first buy"],
  },
};

for (const [name, plan] of Object.entries(plans)) {
  test(`Run states the ${name} plan's buys, cap and blockers before Start on a phone`, async ({ journey }) => {
    const { page, workstation } = journey;
    const pack = { ...starter, schema_version: 1.1, id: `scheduled-review-${name}`,
      risk: { ...starter.risk, max_account_pct: 10 }, execution: plan.execution };
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    await page.getByRole("button", { name: "Create new owned strategy", exact: true }).click();
    await (await openTechnicalJson(page)).fill(JSON.stringify(pack));
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("editor-revision-id")).toBeVisible();
    await validateRevision(page, "validated");
    await page.getByTestId("editor-open-in-run").click();
    const form = page.getByTestId("paper-arm-form");
    await expect(form).toBeVisible();
    await page.locator("#paper-arm-venue").selectOption("kraken");
    await page.locator("#paper-arm-balance").fill("1000");
    const summary = form.getByTestId("paper-run-summary");
    await expect(summary).toContainText("Kraken · SUI/USD");
    for (const term of plan.terms) await expect(summary).toContainText(term);
    await expect(summary).toContainText("or 10% of the paper balance at start if that is less.");
    await expect(summary).toContainText("an amount under the exchange's minimum order or a used-up cap can skip a due buy.");
    await expect(summary).not.toContainText("Unknown");
    if (name === "recurring") {
      // 10% of 500 binds under the plan's own 60.
      await page.locator("#paper-arm-balance").fill("500");
      await expect(summary).toContainText("With 500, the cap is 50: 2 buys at most: 25, then 25.");
    }
    expect(await summary.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    const submit = form.getByTestId("paper-arm-submit");
    expect((await summary.boundingBox())!.y).toBeLessThan((await submit.boundingBox())!.y);
    journey.assertGuards();
  });
}
