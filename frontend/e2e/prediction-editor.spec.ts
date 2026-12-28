import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ predictionVenueFixtures: true });

test("compare two price thresholds, then arm and exit the exact replayed paper pack", async ({ journey }) => {
  const { page } = journey;
  // Match the deterministic venue clock used by BrowserVenueFixtures.
  const now = 1796256000000;
  await page.clock.setFixedTime(new Date(now));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await page.getByLabel("Provider").selectOption("kalshi");
  await page.locator(".market-list a").first().click();
  await page.getByRole("button", { name: "Paper trade this market" }).click();
  await page.getByLabel("Strategy setup").selectOption("threshold");
  await page.getByLabel("Maximum ask").fill("0.49");
  await page.getByLabel("YES probability").fill("0.90");
  await page.getByLabel("Estimate source").fill("Synthetic forecast");
  await page.getByRole("button", { name: "Use now and expire in 1 hour" }).click();
  await page.getByLabel("Run ID").fill("threshold-paper");
  await page.getByLabel("Position sizing").selectOption("percent");
  await page.getByLabel("Available cash (%)").fill("50");
  await page.getByText("Exposure and daily loss limits", { exact: true }).click();
  await page.getByLabel("Capital per market").fill("10");
  await page.getByLabel("Category exposure limit").fill("15");
  await page.getByLabel("Daily loss limit").fill("8");
  await page.getByText("Take profit and stop loss", { exact: true }).click();
  await page.getByLabel("Stop loss bid").fill("0.40");
  await page.getByRole("button", { name: "Validate pack" }).click();
  await expect(page.getByText(/Valid pack · Kalshi/)).toContainText("Simulated allocation 10");
  await page.setViewportSize({ width: 320, height: 740 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("button", { name: "Use in replay" }).click();
  for (let count = 1; count <= 4; count++) {
    await page.getByRole("button", { name: "Capture observation" }).click();
    await expect(page.getByText(/Captured source/)).toContainText(count + " observation");
  }
  const replay = page.getByRole("region", { name: "Replay result" });
  await page.getByRole("button", { name: "Replay recording" }).click();
  await expect(replay).toContainText("ask above threshold");
  await replay.getByRole("button", { name: "Pin as baseline" }).click();

  // The second threshold permits the recorded ask. The next bid triggers an
  // exit, which also needs a later observation before a sale is possible.
  await page.getByLabel("Maximum ask").fill("0.50");
  await page.getByRole("button", { name: "Validate pack" }).click();
  await page.getByRole("button", { name: "Use in replay" }).click();
  await page.getByRole("button", { name: "Replay recording" }).click();
  const fills = replay.getByRole("row", { name: /Orders with fills/ });
  await expect(fills.getByRole("cell")).toHaveText(["0", "2"]);
  await replay.getByText("Model and recording details").click();
  const revision = await replay.getByText(/Strategy SHA-256/).locator("code").innerText();
  await page.getByRole("button", { name: "Prediction paper runs" }).click();
  await expect(page.getByText("No prediction paper runs yet.")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("button", { name: "Start paper run", exact: true }).click();
  const run = page.getByRole("article", { name: "threshold-paper" });
  await expect(run).toContainText("Waiting for the first paper check");
  await run.getByText("Strategy and estimate").click();
  await run.getByRole("button", { name: "Export strategy pack" }).click();
  await expect(run.locator("code")).toHaveText(revision);
  await run.getByRole("button", { name: "Check market now" }).click();
  await expect(run).toContainText("Last decision · filled");
  await run.getByRole("button", { name: "Pause entries" }).click();
  await expect(run.getByRole("button", { name: "Resume entries" })).toBeVisible();
  await run.getByRole("button", { name: "Check market now" }).click();
  await expect(run).toContainText("Last decision · filled · stop loss");
  await expect(run).toContainText("Exited");
  await expect(run).toContainText("Paper order receipts (2)");
  await expect(run.getByRole("button", { name: "Check market now" })).toHaveCount(0);
  journey.assertGuards();
});
