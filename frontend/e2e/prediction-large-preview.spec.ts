import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ predictionVenueFixtures: true });

test("small and sliced files preview the same capture and replay with a checked digest", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await page.getByLabel("Provider").selectOption("kalshi");
  await page.locator(".market-list a").first().click();
  await expect(page.getByRole("row", { name: /Buy YES/ })).toContainText("0.5");
  await page.getByText("Record and replay observations", { exact: true }).click();
  const capture = page.getByRole("button", { name: "Capture observation" });
  await capture.click();
  await expect(page.getByText(/Captured source.*1 observation ·/)).toBeVisible();
  await capture.click();
  await expect(page.getByText(/Captured source.*2 observations ·/)).toBeVisible();
  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export recording" }).click();
  const path = join(workstation.homeDir, "recording.json");
  await (await downloading).saveAs(path);
  const raw = readFileSync(path, "utf8");
  const dates = await page.evaluate(([first, last]) => [first - 60_000, last + 60_000].map(at =>
    new Date(at - new Date(at).getTimezoneOffset() * 60_000).toISOString().slice(0, 19)),
    JSON.parse(raw).observations.map((row: { captured_at_ms: number }) => row.captured_at_ms));
  const padding = " ".repeat(2 * 1024 * 1024);
  const preview = page.getByRole("region", { name: "Recording preview" });
  const choose = async (text: string) => {
    await page.getByLabel("Import recording").setInputFiles({
      name: "recording.json", mimeType: "application/json", buffer: Buffer.from(text),
    });
    await page.getByRole("button", { name: "Preview recording" }).click();
  };
  let digest = "";
  for (const text of [raw, padding + raw]) {
    await page.getByRole("button", { name: "Clear recording" }).click();
    await choose(text);
    await expect(preview.locator("code")).toHaveText(/^[0-9a-f]{64}$/);
    // The pressed button is disabled during the check, so keyboard focus moves on to its result.
    await expect(preview).toBeFocused();
    await expect(preview).toContainText(Buffer.byteLength(text) + " bytes");
    await expect(preview).toContainText("2 of 2 observations have an order book");
    digest ||= await preview.locator("code").innerText();
    await expect(preview.locator("code")).toHaveText(digest);
    await page.getByLabel("Forecast observed").fill(dates[0]);
    await page.getByLabel("Forecast expires").fill(dates[1]);
    await page.getByLabel("Forecast source").fill("Fixture");
    await page.getByLabel("YES probability").fill("0.9");
    await page.getByRole("button", { name: "Replay recording" }).click();
    const result = page.getByRole("region", { name: "Replay result" });
    await expect(result).toContainText("filled 1");
    await expect(result).toContainText(digest);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await choose(padding + raw.replace('"provider":', '"provider":"kalshi","provider":'));
  await expect(page.getByText("Invalid recording. Check its JSON, observation times and books.")).toBeVisible();
  await expect(preview).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Replay result" })).toHaveCount(0);
  journey.assertGuards();
});
