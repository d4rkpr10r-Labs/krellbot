import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("browse a provider, inspect its contract, and restore the market on reload", async ({ journey }) => {
  const { page } = journey;
  const observed = { origin: "Fixture", observed_at_ms: Date.now(), stale: false };
  await page.route("**/api/v1/markets/prediction**", async route => {
    const url = new URL(route.request().url());
    const provider = url.searchParams.get("provider");
    const market_id = provider === "kalshi" ? "TEST-WEATHER" : "12345";
    const market = { provider, market_id, status: "open", title: provider + " weather fixture", close_time: null };
    const price = { price: "0.42", quantity: "17" };
    const payload = url.pathname.endsWith("/book")
      ? { ...observed, yes_asks: [price], yes_bids: [], no_asks: [], no_bids: [] }
      : url.pathname.endsWith("/" + market_id)
        ? { ...observed, ...market, rules: "Resolves from the fixture station's daily reading." }
        : { ...observed, markets: [market], next_cursor: null };
    await route.fulfill({ json: payload });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await expect(page.getByRole("link", { name: "kalshi weather fixture" })).toBeVisible();
  await page.getByLabel("Provider").selectOption("polymarket");
  await page.getByRole("link", { name: "polymarket weather fixture" }).click();
  await expect(page).toHaveURL(/view=markets.*provider=polymarket.*market=12345/);
  await expect(page.getByRole("region", { name: "Contract details" })).toBeFocused();
  await expect(page.getByRole("row", { name: /Buy YES/ })).toContainText("0.42");
  await page.reload();
  await expect(page.getByRole("heading", { name: "polymarket weather fixture" })).toBeVisible();
  await page.getByRole("button", { name: /Resolution rules/ }).click();
  await expect(page.getByText("Resolves from the fixture station's daily reading.")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.setViewportSize({ width: 320, height: 740 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Browse contracts" })).toBeFocused();
  await expect(page.getByRole("link", { name: "polymarket weather fixture" })).toBeVisible();
  journey.assertGuards();
});
