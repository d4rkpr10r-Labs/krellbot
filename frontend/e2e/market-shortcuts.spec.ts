import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

/** Each jump, its panel, and where focus lands in it: the panel, or the heading that panel already focuses. */
const JUMPS = [
  { name: "Paper runs", region: "Prediction paper runs", heading: null },
  { name: "Wallets", region: "Wallet research", heading: "Polymarket wallet research" },
  { name: "Feed", region: "Discovery feed", heading: "Discovery feed" },
  { name: "Watchlist", region: "Watchlist", heading: null },
] as const;

for (const width of [390, 1440]) {
  test(`contract search fits the first viewport and the jumps keep the search, provider and URL at ${width}px`, async ({ journey }) => {
    const { page } = journey;
    await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ json: {
      origin: "Fixture", observed_at_ms: Date.now(), stale: false,
      markets: [{ provider: "kalshi", market_id: "KX-TEST", status: "open", title: "Fixture weather", close_time: null }],
      next_cursor: null,
    } }));
    const reads: string[] = [];
    page.on("request", request => {
      const path = new URL(request.url()).pathname;
      if (/^\/api\/v1\/(markets\/prediction|prediction-)/.test(path)) reads.push(request.method() + " " + path);
    });
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await expect(page.getByRole("link", { name: "Fixture weather" })).toBeVisible();
    const search = page.getByRole("searchbox", { name: "Search contracts" });
    await expect(search).toBeInViewport({ ratio: 1 });
    await search.fill("weather");
    const url = page.url();
    const opened = reads.length;
    const jumps = page.getByRole("navigation", { name: "Market shortcuts" });
    const header = await page.locator(".kbot-shell__header").boundingBox();
    for (const jump of JUMPS) {
      const button = jumps.getByRole("button", { name: jump.name, exact: true });
      if (width === 390) expect((await button.boundingBox())?.height).toBeGreaterThanOrEqual(44);
      await button.press("Enter");
      const region = page.getByRole("region", { name: jump.region, exact: true });
      const target = jump.heading ? region.getByRole("heading", { name: jump.heading, exact: true }) : region;
      await expect(target).toBeFocused();
      await expect(target).toBeInViewport();
      // In view means clear of the sticky header too, not scrolled up underneath it.
      expect((await target.boundingBox())!.y, jump.name).toBeGreaterThanOrEqual(header!.y + header!.height - 1);
    }
    await expect(page.getByRole("button", { name: "Prediction paper runs" })).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByRole("button", { name: "Open watchlist" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Open wallet research" })).toBeVisible();
    await expect(search).toHaveValue("weather");
    await expect(page.getByRole("combobox", { name: "Provider", exact: true })).toHaveValue("kalshi");
    expect(page.url()).toBe(url);
    expect(reads.slice(opened), "a jump reads nothing").toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
