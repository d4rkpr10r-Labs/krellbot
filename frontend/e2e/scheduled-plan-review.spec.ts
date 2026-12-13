import { test, expect } from "./journey-harness/journey-harness";
import { clickNav, validateRevision } from "../journeys/helpers/journey-steps";

for (const [name, terms] of [
  ["recurring", /25 quote units.*60 quote units/],
  ["scaled", /30% at \+5%.*70% at \+10%.*40%.*60%/],
  ["timed", /limit of 10.*2 bars.*6 bars after the first fill/],
] as const) {
  test("Run explains " + name + " before a first purchase", async ({journey}) => {
    const {page, workstation} = journey;
    await page.setViewportSize({width:390, height:844});
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    await page.getByText("Paper plan examples", {exact:true}).click();
    await page.getByRole("combobox", {name:"Example plan"}).selectOption(name);
    await page.getByRole("button", {name:"Use as new draft"}).click();
    await page.getByRole("button", {name:"Save", exact:true}).click();
    await expect(page.getByTestId("editor-revision-id")).toBeVisible();
    await validateRevision(page, "validated");
    await page.getByTestId("editor-open-in-run").click();
    const form = page.getByTestId("paper-arm-form");
    await expect(form).toBeVisible();
    await page.locator("#paper-arm-venue").selectOption("kraken");
    await page.locator("#paper-arm-balance").fill("1000");
    const summary = form.getByTestId("paper-run-summary");
    await expect(summary).toContainText(terms);
    await expect(summary).toContainText("10% of starting cash");
    await expect(summary).toContainText("15%");
    await expect(summary).toContainText("freeze");
    expect(await summary.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    expect((await summary.boundingBox())!.y).toBeLessThan((await form.getByTestId("paper-arm-submit").boundingBox())!.y);
  });
}
