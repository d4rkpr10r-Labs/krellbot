import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test("first viewport reaches discovery search and preserves the provider on tool jumps at " + width, async ({ journey }) => {
    const { page } = journey;
    const reads: string[] = [];
    await page.route("**/api/v1/markets/prediction**", async route => {
      reads.push(route.request().url());
      await route.fulfill({json: {
        origin: "Fixture", observed_at_ms: Date.now(), stale: false,
        markets: [{provider: "kalshi", market_id: "KX-TEST", status: "open", title: "Fixture weather", close_time: null}],
        next_cursor: null,
      }});
    });
    await page.setViewportSize({width, height: width === 390 ? 844 : 900});
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await expect(page.getByRole("link", {name: "Fixture weather"})).toBeVisible();
    const search = page.getByRole("searchbox", { name: "Search contracts" });
    await expect(search).toBeInViewport({ratio: 1});
    await search.fill("weather");
    const nav = page.getByRole("navigation", {name: "Market shortcuts"});
    for (const [name, label] of [
      ["Watchlist", "Watchlist"], ["Feed", "Discovery feed"],
      ["Paper runs", "Prediction paper runs"], ["Wallets", "Wallet research"],
    ]) {
      const target = nav.getByRole("button", {name});
      if (width === 390) expect((await target.boundingBox())?.height).toBeGreaterThanOrEqual(44);
      await target.press("Enter");
      const panel = page.getByRole("region", { name: label });
      await expect(panel).toBeFocused();
      await expect(panel).toBeInViewport();
    }
    await expect(search).toHaveValue("weather");
    await expect(page.getByLabel("Provider", { exact: true })).toHaveValue("kalshi");
    expect(reads).toHaveLength(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
