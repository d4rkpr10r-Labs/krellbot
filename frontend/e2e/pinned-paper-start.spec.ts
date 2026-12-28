/**
 * A fresh home at 390×844 with dated public venue fixtures (docs/prediction-markets.md, ADR 0818).
 *
 * An event setup offers its own venue's made-up example before a pack starts a run. Both replay steps reach only
 * the isolated replay route and leave the setup as it was. The started run's card then explains its first fill
 * from its own receipt: side, size, cost, fees, the book's later venue stamp, the minimum edge and the maximum loss.
 * Only the local paper engine executes, behind the journey's network and command guards. Every wait is an auto-waiting
 * assertion; no step sleeps on time.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ predictionVenueFixtures: true });

// The fixture books: Kalshi YES asks 0.50, Polymarket NO asks 0.40, 20 contracts each.
const VENUES = {
  kalshi: {
    name: "Kalshi", unit: "USD", probability: "0.90", example: "97.4125 USD",
    fill: "First fill · 5 YES contracts for 2.5 USD plus 0.0875 USD in fees, from a book the venue stamped ",
    estimate: "This decision estimated 0.3825.",
    loss: "Maximum loss · 2.5875 USD, the cost plus fees, if YES pays nothing.",
  },
  polymarket: {
    name: "Polymarket", unit: "pUSD", probability: "0.10", example: "97.4375 pUSD",
    fill: "First fill · 5 NO contracts for 2 pUSD plus 0.06 pUSD in fees, from a book the venue stamped ",
    estimate: "This decision estimated 0.488.",
    loss: "Maximum loss · 2.06 pUSD, the cost plus fees, if NO pays nothing.",
  },
} as const;

for (const provider of ["kalshi", "polymarket"] as const) {
  test(`a ${provider} setup offers its own example before a pack starts, and the card explains the first fill`, async ({ journey }) => {
    const { page, workstation } = journey;
    const venue = VENUES[provider];
    const predictionWrites = () => journey.guards.commands.records
      .map(record => new URL(record.url).pathname).filter(path => path.startsWith("/api/v1/prediction"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await page.getByLabel("Provider").selectOption(provider);
    await page.locator(".market-list a").first().click();
    await expect(page.getByRole("row", { name: /Buy YES/ })).toBeVisible();
    const market = new URL(page.url()).searchParams.get("market");
    expect(market).toBeTruthy();
    await page.getByRole("button", { name: "Paper trade this market" }).click();
    await expect(page.getByTestId("event-contract")).toContainText(market!);

    const guide = page.locator("details", {
      has: page.locator("summary", { hasText: `Try a made-up ${venue.name} example first` }),
    });
    await guide.locator("summary").click();
    await expect(guide.getByLabel("Example venue")).toHaveCount(0);
    await guide.getByRole("button", { name: "Replay the repeated book" }).click();
    await expect(guide.getByRole("status")).toContainText("Both books have the same timestamp");
    await guide.getByRole("button", { name: "Replay a later book" }).click();
    await expect(guide.getByRole("status")).toContainText("5 YES contracts filled");
    await expect(guide.getByRole("status")).toContainText("Remaining cash " + venue.example);
    await expect(page.getByRole("group", { name: "Your estimate" }).getByLabel(/YES probability/)).toHaveValue("");
    expect(predictionWrites()).toEqual(["/api/v1/prediction-replay", "/api/v1/prediction-replay"]);
    await guide.locator("summary").click();

    const pack = JSON.parse(readFileSync(join(REPO_ROOT, "tests/fixtures/predictions/probability-edge-v2.json"), "utf8"));
    pack.id = "first-fill-" + provider;
    pack.market = { provider, market_id: market };
    pack.forecast.probability_yes = venue.probability;
    pack.risk.per_order_contracts = "5";
    await page.getByLabel("Strategy setup").selectOption("pack");
    await page.getByLabel("Strategy pack JSON").setInputFiles({
      name: "strategy.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(pack)),
    });
    const review = page.getByTestId("paper-run-summary");
    await expect(review).toContainText("at least 0.04 per contract");
    await expect(review).toContainText("Up to 5 contracts");
    await expect(review).toContainText("No fill without a newer book");
    await page.getByRole("button", { name: "Start paper run from pack" }).click();

    const card = page.getByRole("article", { name: pack.id });
    await card.getByRole("button", { name: "Check market now" }).click();
    await expect(card).toContainText("Last decision · filled");
    await expect(card.getByText(/^First fill/)).toContainText(venue.fill);
    await expect(card.getByText(/^First fill/)).toContainText(/ later than the decision\.$/);
    await expect(card.getByText(/^Why it bought/)).toHaveText(
      "Why it bought · its estimated edge after fees had to be at least 0.04 per contract. " + venue.estimate);
    await expect(card.getByText(/^Maximum loss/)).toHaveText(venue.loss);
    await card.getByText("Paper order receipts (1)").click();
    await expect(card).toContainText("Filled 5 of 5");
    expect(predictionWrites()).toEqual(["/api/v1/prediction-replay", "/api/v1/prediction-replay",
      "/api/v1/prediction-paper/arm", "/api/v1/prediction-paper/tick"]);
    journey.assertGuards();
  });
}
