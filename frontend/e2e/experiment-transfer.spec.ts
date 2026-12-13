import { expect, test } from "./journey-harness/journey-harness";
import { startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test("a synthetic draft verifies on a second clean workstation", async ({journey}) => {
  const { page } = journey;
  async function open(url: string) {
    await page.goto(url);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Research");
    await page.getByText("Portable experiments", { exact:true }).click();
  }
  await open(journey.workstation.baseURL);
  await page.getByRole("button", {name:"Create experiment"}).click();
  const downloading = page.waitForEvent("download");
  await page.getByRole("button", {name:"Download experiment"}).click();
  const file = await (await downloading).path();
  const receiver = await startJourneyWorkstation();
  try {
    expect(receiver.homeDir).not.toEqual(journey.workstation.homeDir);
    await page.context().clearCookies();
    await page.setViewportSize({width:390,height:844});
    await open(receiver.baseURL);
    await page.getByLabel("Experiment file").setInputFiles(file);
    await page.getByRole("button", {name:"Inspect draft"}).click();
    await expect(page.getByText("Draft · 50 steps")).toBeVisible();
    await expect(page.getByText(/Verified 50 steps/)).toHaveCount(0);
    await page.getByRole("button", {name:"Verify experiment"}).click();
    await expect(page.getByText(/Verified 50 steps/)).toBeVisible();
    await page.getByRole("button", {name:"Check for future reads"}).click();
    await expect(page.getByText(/No earlier changes in these tests/)).toBeVisible();
    receiver.commandLog.assertAll();
  } finally {
    await receiver.stop();
  }
});
