import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({predictionVenueFixtures:true});

test("keep a local replay and reopen a decision from a closed history", async ({journey}) => {
  const {page, workstation} = journey;
  await page.setViewportSize({width:390,height:844});
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Markets");
  await page.locator(".market-list a").first().click();
  await page.getByText("Record and replay observations",{exact:true}).click();
  const times = [];
  for (let i=0; i<2; i++) {
    const next = page.waitForResponse(r=>r.url().includes("/observation?"));
    await page.getByRole("button",{name:"Capture observation"}).click();
    times.push((await (await next).json()).observations[0].captured_at_ms);
  }
  const dates = await page.evaluate(([a,b])=>[a-60000,b+60000].map(t=>
    new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,19)),times);
  await page.getByLabel("Forecast observed").fill(dates[0]);
  await page.getByLabel("Forecast expires").fill(dates[1]);
  await page.getByLabel("Forecast source").fill("Local test");
  await page.getByLabel("YES probability").fill("0.9");
  await page.getByLabel("Keep this replay in local history").check();
  await page.getByRole("button",{name:"Replay recording"}).click();
  await expect(page.getByText(/Saved in Replay history/)).toBeVisible();
  await page.reload();
  await journey.waitForSessionReady(page);
  await page.getByText("Replay history",{exact:true}).click();
  await expect(page.getByText(/^Decision 2 /)).toHaveCount(0);
  await page.getByRole("button",{name:/^Replay [a-f0-9]{12}$/}).click();
  await page.getByText(/^Decision 2 /).click();
  const result = page.getByRole("region",{name:"Recomputed replay"}).locator("details[open]");
  await expect(result).toHaveCount(1);
  await expect(result.getByText("0.5000",{exact:true})).toBeVisible();
  await expect(result.getByText("0.0175",{exact:true})).toBeVisible();
  await expect(result.getByText("99.4825",{exact:true})).toBeVisible();
  await expect(result.getByText("Recorded best ask")).toBeVisible();
  await expect(result.getByText(/Settlement unknown/)).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  journey.assertGuards();
});
