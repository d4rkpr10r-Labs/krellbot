import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ predictionVenueFixtures: true });

for (const provider of ["kalshi", "polymarket"] as const) {
  test(provider + " strategy packs and recordings round-trip through the local workstation", async ({ journey }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await page.getByLabel("Provider").selectOption(provider);
    await page.locator(".market-list a").first().click();
    const market = new URL(page.url()).searchParams.get("market");
    await expect(page.getByRole("row", { name: /Buy YES/ })).toContainText(provider === "kalshi" ? "0.5" : "0.62");

    const pack = JSON.parse(readFileSync(join(REPO_ROOT, "tests/fixtures/predictions/probability-edge-v2.json"), "utf8"));
    pack.id = "portable-" + provider;
    pack.market = { provider, market_id: market };
    pack.forecast.probability_yes = provider === "kalshi" ? "0.9000" : "0.1000";
    pack.minimum_edge = "0.0100";
    Object.assign(pack.risk, { per_order_contracts: "5.00", per_market_capital: "10.0", per_run_capital: "14", max_loss: "8.250000" });

    await page.getByRole("button", { name: "Paper trade this market" }).click();
    await page.getByLabel("Strategy setup").selectOption("pack");
    await page.getByLabel("Strategy pack JSON").setInputFiles({
      name: "strategy.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(pack)),
    });
    await expect(page.getByRole("heading", { name: pack.id })).toBeVisible();
    await page.getByRole("button", { name: "Start paper run from pack" }).click();
    const run = page.getByRole("article", { name: pack.id });
    await expect(page.getByRole("region", { name: "Prediction paper runs" })).toBeFocused();
    await expect(run).toContainText("8.25");
    await run.getByText("Strategy and estimate").click();
    const downloadingPack = page.waitForEvent("download");
    await run.getByRole("button", { name: "Export strategy pack" }).click();
    const packPath = join(workstation.homeDir, "exported-pack.json");
    await (await downloadingPack).saveAs(packPath);
    expect(JSON.parse(readFileSync(packPath, "utf8"))).toEqual(pack);
    await expect(run.locator("code")).toHaveText(/^[0-9a-f]{64}$/);

    await page.getByRole("button", { name: "Paper trade this market" }).click();
    await page.getByLabel("Strategy pack JSON").setInputFiles(packPath);
    await page.getByRole("button", { name: "Start paper run from pack" }).click();
    await expect(page.getByRole("button", { name: "Start paper run from pack" })).toHaveCount(0);
    await expect(run).toHaveCount(1);
    await run.getByRole("button", { name: "Check market now" }).click();
    await expect(run).toContainText("Last decision · filled");
    await run.getByText("Paper order receipts (1)").click();
    await expect(run).toContainText("Filled 5 of 5");
    await run.getByRole("button", { name: "Pause entries" }).click();
    await expect(run.getByRole("button", { name: "Resume entries" })).toBeVisible();

    await page.getByText("Record and replay observations", { exact: true }).click();
    const capture = page.getByRole("button", { name: "Capture observation" });
    await capture.click();
    await expect(page.getByText(/Captured source.*1 observation ·/)).toBeVisible();
    await capture.click();
    await expect(page.getByText(/Captured source.*2 observations ·/)).toBeVisible();
    writeFileSync(join(workstation.homeDir, "market-final"), "");
    await capture.click();
    await expect(page.getByText(/Captured source.*3 observations ·/)).toBeVisible();
    await run.getByRole("button", { name: "Check market now" }).click();
    await expect(run).toContainText("Last decision · settled");
    await run.getByText("Positions (1)").click();
    await expect(run).toContainText("Payout 5");

    const downloadingRecording = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export recording" }).click();
    const recordingPath = join(workstation.homeDir, "exported-observations.json");
    await (await downloadingRecording).saveAs(recordingPath);
    const recording = JSON.parse(readFileSync(recordingPath, "utf8"));
    expect(recording.provider).toBe(provider);
    expect(recording.observations).toHaveLength(3);

    // Remove all prior React state; the provider now fails for every read.
    writeFileSync(join(workstation.homeDir, "provider-unavailable"), "");
    await page.reload();
    await expect(page.getByRole("alert")).toHaveCount(2);
    await page.getByText("Record and replay observations", { exact: true }).click();
    await page.getByLabel("Import recording").setInputFiles(recordingPath);
    await expect(page.getByText(/Imported file.*3 observations ·/)).toBeVisible();
    const dates = await page.evaluate(([first, last]) => [first - 60_000, last + 60_000].map(at =>
      new Date(at - new Date(at).getTimezoneOffset() * 60_000).toISOString().slice(0, 19)),
      [recording.observations[0].captured_at_ms, recording.observations[2].captured_at_ms]);
    await page.getByLabel("Forecast observed").fill(dates[0]);
    await page.getByLabel("Forecast expires").fill(dates[1]);
    await page.getByLabel("Forecast source").fill("Fixture forecast");
    await page.getByLabel("YES probability").fill(pack.forecast.probability_yes);
    await page.getByLabel("Maximum contracts").fill("5");
    await page.getByRole("button", { name: "Replay recording" }).click();
    const result = page.getByRole("region", { name: "Replay result" });
    await expect(result).toContainText("filled 5");
    await expect(result).toContainText("settled");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.setViewportSize({ width: 320, height: 740 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });

  test(provider + " recording preview counts bytes, gaps and order books before replay", async ({ journey }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await page.getByLabel("Provider").selectOption(provider);
    await page.locator(".market-list a").first().click();
    const market = new URL(page.url()).searchParams.get("market");
    const recordingPath = join(workstation.homeDir, "preview-recording.json");
    writeFileSync(recordingPath, JSON.stringify({
      format: "krellbot.prediction-recording.v1", provider, market_id: market, source: "Fixture",
      observations: [
        { captured_at_ms: 1_700_000_000_000, book: { yes_bids: [] } },
        { captured_at_ms: 1_700_000_030_000, book: { yes_bids: [] } },
        { captured_at_ms: 1_700_000_120_000 },
      ],
    }));
    await page.getByText("Record and replay observations", { exact: true }).click();
    await page.getByLabel("Import recording").setInputFiles(recordingPath);
    await expect(page.getByText(/Imported file.*3 observations ·/)).toBeVisible();
    const preview = page.getByRole("region", { name: "Recording preview" });
    await expect(preview).toContainText(readFileSync(recordingPath).byteLength + " bytes");
    await expect(preview).toContainText("1 gap over 60 seconds");
    await expect(preview).toContainText("2 of 3 observations have an order book");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
