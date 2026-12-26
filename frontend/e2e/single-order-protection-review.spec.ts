import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav, openTechnicalJson, validateRevision } from "../journeys/helpers/journey-steps";

// The shipped crossover starter's single-order rules with two entry protections (docs/pack-format.md).
// Nothing is started: the review is read before Start, and no paper order is placed.
const starter = JSON.parse(readFileSync(join(REPO_ROOT, "src/krellbot/packs/examples/starter-dual-ma-crossover.json"), "utf8"));
const pack = {
  ...starter,
  id: "single-order-protection-review",
  risk: { ...starter.risk, protections: { version: 1, cooldown: { lock_bars: 2 }, stoploss_guard: { lock_bars: 4, trades: 3, stops: 2 } } },
};
const sentence = "Its cooldown (2 bars) and stop-loss guard (4 bars) can hold new buys after a closed trade.";

test("Run names a single-order strategy's entry protections before Start at 390 and 320 pixels", async ({ journey }) => {
  const { page, workstation } = journey;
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
  const summary = form.getByTestId("paper-run-summary");
  await expect(summary).toContainText("Kraken · SUI/USD");
  await expect(summary).toContainText("insufficient cash can prevent a buy. " + sentence);
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(summary).toContainText(sentence);
    expect(await summary.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
  const submit = form.getByTestId("paper-arm-submit");
  expect((await summary.boundingBox())!.y).toBeLessThan((await submit.boundingBox())!.y);
  journey.assertGuards();
});
