import { test, expect } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav, libraryRowFor, openLibrary, validateRevision } from "../journeys/helpers/journey-steps";

test("a basket example has one identifiable pool and reopens from the library for closure", async ({journey})=>{
  const {page,workstation} = journey;
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Strategies");
  await page.getByText("Paper plan examples",{exact:true}).click();
  await page.getByRole("combobox",{name:"Example plan"}).selectOption("basket");
  await expect(page.getByTestId("paper-plan-terms")).toContainText("Forward paper account");
  await page.getByRole("button",{name:"Use as new draft"}).click();
  await page.getByRole("button",{name:"Save",exact:true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  const revision = await validateRevision(page,"validated");
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  const title = page.getByText("Forward paper account",{exact:true});
  await title.click();
  await page.getByRole("button",{name:"Enter starting data"}).click();
  const end = Date.now()-30000;
  const bars = [end-7200000,end-3600000].map(when=>[when,10,11,9,10,2].join(",")).join("\n");
  for (const [label,value] of Object.entries({
    "Initial cash":"1000","Trading fee (bps)":"40","BTCUSD candles":bars,"ETHUSD candles":bars,
  })) await page.getByLabel(label,{exact:true}).fill(value);
  await page.getByRole("button",{name:"Start forward paper"}).click();
  const panel = page.locator(".kbot-forward");
  await expect(panel).toContainText("Account active");
  const receipt = await panel.getByRole("status").filter({hasText:"Account active"}).innerText();
  await clickNav(page,"Workstation");
  const risk = page.getByTestId("capital-pools");
  await risk.getByRole("button",{name:/Paper risk dashboard/}).click();
  await expect(risk).toContainText("basket · "+revision.slice(0,12));
  await page.reload();
  await journey.waitForSessionReady(page);
  await clickNav(page,"Strategies");
  await openLibrary(page);
  await libraryRowFor(page,revision).getByRole("button",{name:"Reopen"}).click();
  await title.click();
  await page.getByRole("button",{name:"Read account"}).click();
  await expect(panel).toContainText(receipt);
  await page.getByLabel("Type CLOSE to exit this account").fill("CLOSE");
  await page.getByRole("button",{name:"Request closure"}).click();
  await expect(panel).toContainText("Account closed");
  journey.assertGuards();
});
