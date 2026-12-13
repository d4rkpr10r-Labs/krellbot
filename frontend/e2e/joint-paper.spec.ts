import { resolve } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("a joint BTC draft reproduces a later fill in isolation", async ({ journey }) => {
  const { page } = journey;
  await page.setViewportSize({width:390,height:844});
  await page.route("**/api/v1/markets/prediction**", route=>route.fulfill({
    json:{origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null},
  }));
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Markets");
  await page.getByText("Joint BTC paper experiment", {exact:true}).click();
  await page.getByLabel("Joint pack JSON").setInputFiles(resolve("../docs/examples/joint/pack.json"));
  await page.getByRole("button",{name:"Inspect joint pack"}).click();
  await expect(page.getByText(/Synthetic BTC\/USD test index/)).toBeVisible();
  await page.getByRole("button",{name:"Save as draft"}).click();
  await page.getByLabel("Spot and event inputs JSON").setInputFiles(resolve("../docs/examples/joint/inputs.json"));
  await page.getByRole("button",{name:"Replay joint decision"}).click();
  await expect(page.getByText(/Blended YES probability · 0.55/)).toBeVisible();
  await expect(page.getByText(/buy yes · 2 at 0.5 · Fee 0.035/)).toBeVisible();
  await expect(page.getByText(/settled · Cash 5.165 · Payout 2/)).toBeVisible();
  expect(await page.getByTestId("joint-paper").evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  journey.assertGuards();
});
