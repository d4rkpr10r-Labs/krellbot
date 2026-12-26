import {test, expect} from "./journey-harness/journey-harness";
import {clickNav} from "../journeys/helpers/journey-steps";

test.use({predictionVenueFixtures:true});

const PASS = "/api/v1/prediction-watchlist/observation-pass";

for(const width of [390, 1440]) {
  test(`continuous capture runs passes only while Markets is open and Stop ends them at ${width}px`, async ({journey})=>{
    const {page, workstation} = journey;
    await page.setViewportSize({width, height:900});
    const passes:string[] = [];
    page.on("request", request=>{
      if(new URL(request.url()).pathname===PASS) passes.push(request.method());
    });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await page.getByLabel("Provider").selectOption("kalshi");
    await expect(page.locator(".market-list a").first()).toHaveAttribute("href", /provider=kalshi/);
    await page.getByRole("button", {name:/^Watch /}).first().click();
    const list = page.getByRole("region", {name:"Watchlist"});
    const capture = list.getByRole("region", {name:"Continuous capture"});
    const start = capture.getByRole("button", {name:"Start continuous capture"});
    const stop = capture.getByRole("button", {name:"Stop continuous capture"});
    await expect(start).toBeEnabled();
    await expect(capture).toContainText("Continuous capture runs only while this page is open.");
    expect(passes, "saving a watch and opening the watchlist start no pass").toEqual([]);

    await start.click();
    await expect(capture.getByRole("status")).toHaveText("Continuous capture is on.");
    await expect(capture.getByText(/^Last pass \d{1,2}:\d{2}:\d{2} [AP]M · /)).toBeVisible();
    await expect(capture.getByText(/^Next pass \d{1,2}:\d{2}:\d{2} [AP]M$/)).toBeVisible();
    await stop.click();
    await expect(capture.getByRole("status")).toHaveText("Continuous capture stopped.");
    const stopped = passes.length;
    expect(stopped).toBeGreaterThan(0);
    expect(new Set(passes)).toEqual(new Set(["POST"]));
    // No new pass starts after Stop. Two of the page's one-second gaps pass.
    await page.waitForTimeout(2500);
    expect(passes.length).toBe(stopped);

    // The archive holds what the passes captured.
    await list.getByText("Watched recording").click();
    await list.getByRole("button", {name:"Check local coverage"}).click();
    await expect(list).toContainText(/Latest sequence \d+ · captured/);

    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    expect(await capture.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    for(const control of await capture.locator("button").all()) {
      expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }

    // Leaving Markets ends capture too: no pass starts while another view is open.
    await start.click();
    await expect(capture.getByText(/^Next pass /)).toBeVisible();
    await clickNav(page, "Workspace");
    const left = passes.length;
    await page.waitForTimeout(2500);
    expect(passes.length).toBe(left);
    journey.assertGuards();
  });
}
