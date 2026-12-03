import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";

test.use({ predictionVenueFixtures: true });

test("loads and exports trades and candles for a retired Kalshi ticker from the browser", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto(workstation.baseURL + "?view=markets&provider=kalshi");
  await journey.waitForSessionReady(page);
  await page.getByText("Historical trades and candles", { exact: true }).click();
  await page.getByLabel("Kalshi ticker").fill("KXTEST-ARCHIVE");
  const [from, to] = await page.evaluate(() => [1_699_999_880, 1_700_000_900].map(seconds => {
    const date = new Date(seconds * 1000);
    return new Date(date.valueOf() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  }));
  await page.getByLabel("History starts").fill(from);
  await page.getByLabel("History ends").fill(to);
  await page.getByRole("button", { name: "Load history" }).click();
  const result = page.getByRole("region", { name: "Historical data result" });
  await expect(result).toContainText("live + historical");
  await expect(result).toContainText("2 rows returned");
  const downloading = page.waitForEvent("download");
  await result.getByRole("button", { name: "Download full history JSON" }).click();
  const path = join(workstation.homeDir, "history.json");
  await (await downloading).saveAs(path);
  expect(JSON.parse(readFileSync(path, "utf8")).rows.map((trade: { trade_id: string }) => trade.trade_id))
    .toEqual(["before-cutoff", "after-cutoff"]);

  await page.getByRole("combobox", { name: "Historical data", exact: true }).selectOption("candles");
  await page.getByLabel("Candle interval").selectOption("1");
  await page.getByRole("button", { name: "Load history" }).click();
  await expect(result).toContainText("1-minute candles");
  await expect(result).toContainText("1 row returned");
  await result.getByText(/Coverage gaps/).click();
  await expect(result.getByRole("table")).toContainText("0.6");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  journey.assertGuards();
});
