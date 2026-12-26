import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("approve the exact pair, expose the two unpaired contracts and revoke without placing an order", async ({journey}) => {
  const {page}=journey;
  // Public catalogue only. The shortlist, review, study and rejection use the real local endpoints.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({json:{
    origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null,
  }}));
  await page.setViewportSize({width:390,height:844});
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Markets");
  const panel=page.getByRole("region",{name:"Cross-venue research"});
  await panel.getByRole("button",{name:"Compare two venues"}).click();
  await expect(panel).toContainText("no unedited Kalshi and Polymarket pair can be approved yet");
  await panel.getByRole("button",{name:"Try synthetic example"}).click();

  // The opposite question pairs up for review but cannot be approved.
  await panel.getByRole("button",{name:"Review KXTEST-26DEC-T42 and 124"}).click();
  await expect(panel).toContainText("Approval is blocked");
  await expect(panel.getByRole("button",{name:"Approve exact terms…"})).toHaveCount(0);

  await panel.getByRole("button",{name:"Review KXTEST-26DEC-T42 and 123"}).click();
  await expect(panel).toContainText("Not shown to be the same bet.");
  await expect(panel.getByRole("region",{name:"Kalshi terms"})).toContainText("fee waived until 2026-12-10 00:00:00 UTC");
  await expect(panel.getByRole("button",{name:"Simulate pair"})).toHaveCount(0);
  await panel.getByRole("button",{name:"Approve exact terms…"}).click();
  await expect(panel.getByRole("heading",{name:"Approve these exact terms?"})).toBeFocused();
  await expect(panel.getByRole("button",{name:"Confirm approval"})).toBeDisabled();
  await panel.getByRole("checkbox",{name:/approve this digest/}).check();
  await panel.getByRole("button",{name:"Confirm approval"}).click();
  await expect(panel.getByText("Same bet.")).toBeVisible();

  await panel.getByRole("button",{name:"Simulate pair"}).click();
  const result=panel.getByRole("region",{name:"Paired simulation"});
  await expect(result.getByRole("heading",{level:3})).toHaveText("3 matched · 2 unmatched on Polymarket");
  await expect(result).toContainText("2 Polymarket contracts have no partner on Kalshi");
  await expect(result).toContainText("Cost 2.06 pUSD");
  await expect(result).toContainText("Cost 1.5 USD");
  expect(await panel.evaluate(node => node.scrollWidth-node.clientWidth)).toBeLessThanOrEqual(1);

  await panel.getByRole("button",{name:"Reject and revoke this pair"}).click();
  await expect(panel).toContainText("1 candidate");
  await expect(result).toHaveCount(0);
  await expect(panel.getByRole("button",{name:"Review KXTEST-26DEC-T42 and 123"})).toHaveCount(0);
});
