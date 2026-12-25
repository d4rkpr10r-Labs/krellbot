import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";
import { armPaper } from "../journeys/helpers/paper-steps";

test.use({ predictionVenueFixtures: true });

for (const venue of ["spot", "kalshi", "polymarket"]) {
  test(`freeze new entries across ${venue}, then release`, async ({ journey }) => {
    const { page } = journey;
    if (venue === "kalshi") await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    if (venue === "spot") {
      await armPaper(page);
    } else {
      await clickNav(page, "Markets");
      await page.getByLabel("Provider").selectOption(venue);
      await page.locator(".market-list a").first().click();
      await expect(page.getByRole("row", { name: /Buy YES/ })).toBeVisible();
      const pack = JSON.parse(readFileSync(join(REPO_ROOT, "tests/fixtures/predictions/probability-edge-v2.json"), "utf8"));
      pack.market = { provider: venue, market_id: new URL(page.url()).searchParams.get("market") };
      pack.forecast.probability_yes = venue === "kalshi" ? "0.90" : "0.10";
      pack.risk.per_order_contracts = "5";
      await page.getByRole("button", { name: "Paper trade this market" }).click();
      await page.getByLabel("Strategy setup").selectOption("pack");
      await page.getByLabel("Strategy pack JSON").setInputFiles({
        name: "strategy.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(pack)),
      });
      await page.getByRole("button", { name: "Start paper run from pack" }).click();
      const run = page.getByRole("article", { name: pack.id });
      await run.getByRole("button", { name: "Check market now" }).click();
      await expect(run).toContainText("Last decision · filled");
      await run.getByRole("button", { name: "Pause entries" }).click();
      await expect(run.getByRole("button", { name: "Resume entries" })).toBeEnabled();
    }

    await clickNav(page, "Operations");
    await page.getByTestId("ops-kill-reason").fill("synthetic check");
    await page.getByRole("button", { name: "Freeze new entries", exact: true }).click();
    const banner = page.getByTestId("entry-freeze-banner");
    await expect(banner).toContainText("New entries frozen");
    await banner.getByText("What continues?", { exact: false }).click();
    await expect(banner).toContainText("settlement");
    await expect(banner).toContainText("protective exits");
    await expect(banner).toContainText("Committed before freeze");
    await expect(banner).toContainText("1 paper arm");
    await expect(banner).toContainText(venue === "spot" ? "kraken" : venue);
    if (venue !== "spot") await expect(banner).toContainText("1 recorded buy fill");
    await banner.getByText("What continues?", { exact: false }).click();
    await clickNav(page, venue === "spot" ? "Run" : "Markets");
    if (venue !== "spot") {
      await page.getByLabel("Provider").selectOption(venue);
      await page.locator(".market-list a").first().click();
      await page.getByRole("button", { name: "Paper trade this market" }).click();
      await expect(page.getByRole("button", { name: "Start paper run" })).toBeDisabled();
      await page.getByRole("button", { name: "Prediction paper runs" }).click();
      await expect(page.getByRole("button", { name: "Resume entries" })).toBeDisabled();
    }
    await expect(banner).toBeInViewport();
    await page.reload();
    await expect(banner).toBeInViewport();
    await clickNav(page, "Operations");
    await page.getByRole("button", { name: "Release entry freeze" }).click();
    await expect(banner).toHaveCount(0);
    journey.assertGuards();
  });
}

test.describe("first run", () => {
  test.use({ wizardColdOpen: "fresh" });

  test("a freeze from another session stays accessible inside onboarding", async ({ journey }) => {
    const { page } = journey;
    const ready = page.waitForResponse(response => response.url().endsWith("/api/v1/session/bootstrap"));
    await page.goto(journey.workstation.baseURL);
    await ready;
    const wizard = page.getByTestId("first-run-wizard");
    await expect(wizard).toBeVisible();
    const result = await page.evaluate(async () => {
      const csrf = await (await fetch("/api/v1/session/csrf")).json();
      const response = await fetch("/api/v1/commands", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": csrf.csrf_token },
        body: JSON.stringify({ schema_version: "1", command: "operations.kill", payload: { reason: "synthetic" } }),
      });
      return response.json();
    });
    expect(result.ok).toBe(true);
    const banner = wizard.getByTestId("entry-freeze-banner");
    await expect(banner).toBeInViewport();
    await banner.locator("summary").click();
    await expect(banner).toContainText("Committed before freeze");
    journey.assertGuards();
  });
});
