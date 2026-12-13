import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("inspect the exact pair, expose the two unpaired contracts and revoke without placing an order", async ({journey}) => {
  const {page}=journey;
  // Public catalogue only. Review, simulation and rejection use the real local endpoints.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({json:{
    origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null,
  }}));
  await page.setViewportSize({width:390,height:844});
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Markets");
  const panel=page.getByRole("region",{name:"Cross-venue research"});
  await panel.getByRole("button",{name:"Compare two venues"}).click();
  await panel.getByRole("button",{name:"Try synthetic example"}).click();
  await panel.getByRole("button",{name:/Review KX-1/}).click();
  await expect(panel.getByRole("button",{name:"Approve exact terms"})).toBeDisabled();
  await expect(panel.getByRole("button",{name:"Simulate pair"})).toHaveCount(0);
  await panel.getByRole("checkbox",{name:/checked both/}).check();
  await panel.getByRole("button",{name:"Approve exact terms"}).click();
  await panel.getByRole("button",{name:"Simulate pair"}).click();
  const result=panel.getByRole("region",{name:"Paired simulation"});
  await expect(result).toContainText("3 matched");
  await expect(result).toContainText("2 unmatched");
  await expect(result).toContainText("pUSD");
  expect(await panel.evaluate(node => node.scrollWidth-node.clientWidth)).toBeLessThanOrEqual(1);
  await panel.getByRole("button",{name:"Reject this pair locally"}).click();
  await expect(panel).toContainText("0 candidates");
  await expect(result).toHaveCount(0);
});
