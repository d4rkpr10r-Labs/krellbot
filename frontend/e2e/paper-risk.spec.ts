import { test, expect } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode } from "../journeys/helpers/journey-steps";
import { armPaper } from "../journeys/helpers/paper-steps";

for (const width of [390, 1440]) {
  test(`paper risk dashboard at ${width}px persists separate limits and reviews an arm`, async ({journey}) => {
    const {page} = journey;
    await chooseAdvancedRunMode(page);
    await page.setViewportSize({width, height: 900});
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await armPaper(page);
    const panel = page.getByTestId("capital-pools");
    await panel.getByRole("button", {name:/Paper risk dashboard/}).click();
    await expect(panel).toContainText("kraken wallet");
    await expect(panel).toContainText("No pack protections");
    await panel.getByRole("button", {name:"Add loss limit"}).click();
    await panel.getByLabel("Loss amount 1").fill("15.75");
    await panel.getByRole("button", {name:"Save loss limits"}).click();
    await expect(panel).toContainText("Loss limits saved");
    await panel.getByRole("button", {name:"Add event family"}).click();
    await panel.getByLabel("Event IDs 1").fill("kalshi:RAIN\npolymarket:234");
    await panel.getByLabel("Market cap 1").fill("3");
    await panel.getByLabel("USD cap 1", {exact:true}).fill("11.50");
    await panel.getByLabel("pUSD cap 1", {exact:true}).fill("6.20");
    await panel.getByRole("button", {name:"Save event families"}).click();
    await expect(panel).toContainText("Event families saved");
    await expect(panel).toContainText("0 of 3 markets");
    await expect(panel).toContainText("0 of 6.20 pUSD");
    await panel.getByRole("button", {name:/Paper risk dashboard/}).click();
    await panel.getByRole("button", {name:/Paper risk dashboard/}).click();
    await expect(panel.getByLabel("Loss amount 1")).toHaveValue("15.75");
    await expect(panel.getByLabel("USD cap 1", {exact:true})).toHaveValue("11.50");
    await expect(panel.getByLabel("pUSD cap 1", {exact:true})).toHaveValue("6.20");
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
    const controls = panel.locator(".kbot-risk :is(button, input, textarea)");
    expect(await controls.count()).toBeGreaterThanOrEqual(14);
    const small = await controls.evaluateAll(found =>
      found.filter(control => {
        const box = control.getBoundingClientRect();
        return Math.min(box.width, box.height) < 44;
      }).length);
    expect(small).toBe(0);
  });
}
