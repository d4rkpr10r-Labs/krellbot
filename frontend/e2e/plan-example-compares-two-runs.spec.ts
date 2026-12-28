/**
 * Two saved example runs under a plan example in Strategies (docs/offline-examples.md, docs/design-system.md,
 * KRELL-SIGNAL-20261010). On a phone and by keyboard, the runs open from their link with focus on their heading,
 * Tab reaches the setting, choosing the other value changes the figures, and closing returns focus to the link.
 * Every control is at least 44px tall and the page never scrolls sideways. Nothing is requested, and opening the
 * example as a draft then opens the original plan. Every wait is an auto-waiting assertion.
 */
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

test("on a phone a plan example compares two saved runs by keyboard, and its draft is the original", async ({
  journey,
}) => {
  const { page, workstation } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  // Background reads may poll; the runs add no simulation and no write.
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/") && (request.method() !== "GET" || /replay|backtest|stop-variant/.test(path))) {
      calls.push(`${request.method()} ${path}`);
    }
  });

  const examples = page.getByTestId("plan-examples");
  const summary = examples.locator("summary");
  await summary.scrollIntoViewIfNeeded();
  await summary.focus();
  await page.keyboard.press("Enter");
  await examples.getByLabel("Example plan").selectOption({ label: "Recurring buys" });

  const toggle = examples.getByRole("button", { name: /^(Compare two|Close) example runs of Recurring buys$/ });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveText("Close example runs");
  const title = "Recurring buys: what the amount per buy changes";
  const runs = examples.getByRole("region", { name: title });
  await expect(runs.getByRole("heading", { level: 3, name: title })).toBeFocused();
  await expect(runs).toContainText("made-up hourly candles");

  const amount = runs.getByLabel("Amount per buy");
  await page.keyboard.press("Tab");
  await expect(amount).toBeFocused();
  const status = runs.getByRole("status");
  await expect(status).toContainText("Bought 2.490 SUI at 10.00 USD");
  await expect(status).toContainText("5.976 SUI");
  await amount.selectOption({ label: "10 USD" });
  await expect(status).toContainText("Bought 0.996 SUI at 10.00 USD");
  await expect(status).toContainText("3.984 SUI");
  for (const control of [summary, toggle, amount]) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
    .toBeLessThanOrEqual(1);

  await toggle.click();
  await expect(runs).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveText("Compare two example runs");

  // The draft is the original plan, whichever run was shown.
  await examples.getByRole("button", { name: "Open Recurring buys as a draft" }).click();
  await expect(examples.getByRole("status").last()).toHaveText(
    "Recurring buys is in the editor as a new draft. Nothing is saved or started yet. Its rules are in Technical JSON.",
  );
  const raw = await openTechnicalJson(page);
  const draft = JSON.parse(await raw.inputValue());
  expect(draft.execution.budget_schedule.installment_quote).toBe("25");
  expect(calls).toEqual([]);
  journey.assertGuards();
});
