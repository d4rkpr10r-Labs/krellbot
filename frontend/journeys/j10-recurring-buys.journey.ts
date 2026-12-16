/** The repeat-buy example through the real editor, Run, guarded offline ticks and Journal. */
import { test, expect } from "../e2e/journey-harness/journey-harness";
import { armCurrentRevision, clickNav, expandDisclosure, readJournalTicks, validateRevision } from "./helpers/journey-steps";
import { tickPaper } from "./helpers/paper-steps";

test("J10.8 A local example buys a second time, clips the last installment and explains the next skip", async ({journey}) => {
  const {page,workstation} = journey;
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Strategies");
  await page.setViewportSize({width:390,height:844});
  await page.getByText("Paper plan examples",{exact:true}).click();
  const selector = page.getByRole("combobox",{name:"Example plan"});
  await selector.selectOption("recurring");
  await expect(page.getByTestId("paper-plan-terms")).toContainText("SUIUSD");
  expect(await selector.evaluate(el=>el.getBoundingClientRect().height)).toBeGreaterThanOrEqual(44);
  expect(await page.getByTestId("paper-plans").evaluate(el=>el.scrollWidth <= el.clientWidth+1)).toBe(true);
  await page.getByRole("button",{name:"Use as new draft"}).click();
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  await page.getByRole("button",{name:"Save",exact:true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await validateRevision(page,"validated");
  await expect(page.getByLabel("Recurring order details")).toContainText("Total cap 60");
  await page.setViewportSize({width:1440,height:900});
  await armCurrentRevision(page,"kraken","1000");
  await expect(page.getByTestId("paper-status-pack")).toContainText("kraken SUIUSD");
  for (let n=2; n<=5; n++) tickPaper(journey,Array(n).fill(10));
  // At 10 USD a 25 USD budget cannot buy the offline minimum of 5 SUI.
  // Keep those skips, then move the fixture to a price where even 10 USD qualifies.
  for (let n=1; n<=4; n++) tickPaper(journey,[...Array(5).fill(10),...Array(n).fill(1)]);
  await clickNav(page,"Operations");
  await expandDisclosure(page,"ops-journal-panel");
  await page.getByTestId("ops-journal-filter").selectOption("tail-20");
  const journal = page.getByTestId("ops-journal-browse");
  await expect(journal).toContainText("installment skipped (minimum not met)");
  await expect(journal).toContainText("allocated 25 of 60");
  await expect(journal).toContainText("allocated 50 of 60");
  await expect(journal).toContainText("allocated 60 of 60");
  await expect(journal).toContainText("installment skipped (cap reached)");
  const all = readJournalTicks(workstation.homeDir).filter(t=>t.pack==="paper-recurring");
  expect(all).toHaveLength(8);
  for (const t of all.slice(0,4)) expect(t.detail.installment).toMatchObject({reason:"minimum_not_met", allocated:"0"});
  const ticks = all.slice(4);
  expect(ticks.map(t=>t.detail.installment)).toMatchObject([
    {reason:"filled",budget:"25"}, {reason:"filled",budget:"25"},
    {reason:"filled",budget:"10"}, {reason:"cap_reached",allocated:"60"},
  ]);
  expect(Number(ticks[1].detail.owned_qty_after)).toBeGreaterThan(Number(ticks[0].detail.owned_qty_after));
  journey.assertGuards();
});
