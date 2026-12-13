import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const venue of ["spot", "kalshi", "polymarket"]) {
  test(`freeze new entries across ${venue}, then release`, async ({ journey }) => {
    const { page } = journey;
    if (venue === "kalshi") await page.setViewportSize({width:390,height:844});
    if (venue !== "spot") {
      // Only public market reads use fixture data. The entry gate and its report are real.
      const market = {provider: venue, market_id: venue === "kalshi" ? "KXTEST" : "123", title:"Weather fixture", status:"open", close_time:null};
      await page.route("**/api/v1/markets/prediction**", async route => {
        const path = new URL(route.request().url()).pathname;
        const data = path.endsWith("/book") ? {yes_bids:[],no_bids:[],yes_asks:[],no_asks:[]}
          : path.endsWith("/"+market.market_id) ? {...market, rules:"Weather station reading."}
          : {markets:[market],next_cursor:null};
        await route.fulfill({json:{origin: venue+" public data", observed_at_ms: Date.now(), stale:false, ...data}});
      });
    }
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Operations");
    await page.getByTestId("ops-kill-reason").fill("synthetic check");
    await page.getByRole("button", {name:"Freeze new entries",exact:true}).click();
    const banner = page.getByTestId("entry-freeze-banner");
    await expect(banner).toContainText("New entries frozen");
    await banner.getByText("What continues?",{exact:false}).click();
    await expect(banner).toContainText("settlement");
    await expect(banner).toContainText("protective exits");
    await expect(banner).toContainText("Committed before freeze");
    await expect(banner).toContainText("paper arms");
    await banner.getByText("What continues?",{exact:false}).click();
    await clickNav(page, venue === "spot" ? "Run" : "Markets");
    if (venue !== "spot") {
      await page.getByLabel("Provider").selectOption(venue);
      await page.getByRole("link",{name:"Weather fixture"}).click();
      await page.getByRole("button",{name:"Paper trade this market"}).click();
      await expect(page.getByRole("button",{name:"Start paper run"})).toBeDisabled();
    }
    await expect(banner).toBeInViewport();
    await page.reload();
    await expect(banner).toBeInViewport();
    await clickNav(page, "Operations");
    await page.getByRole("button", {name:"Release entry freeze"}).click();
    await expect(banner).toHaveCount(0);
    journey.assertGuards();
  });
}
