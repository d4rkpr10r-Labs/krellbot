import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test("Start and stop an empty watch session at " + width + "px", async ({ journey }) => {
    const { page, workstation, guards } = journey;
    // No saved contracts or pairs. Keep market browsing local, exercise the real session route.
    await page.route("**/api/v1/markets/prediction**", (route) =>
      route.fulfill({ json: { markets: [], next_cursor: null, origin: "Fixture", stale: false, observed_at_ms: Date.now() } }));
    await page.setViewportSize({ width, height: 860 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    await page.getByText("Local book age", { exact: true }).click();
    await page.getByLabel("Book transport").selectOption("auto");
    await page.getByLabel(/Include watched Coinbase/).check();
    const actions = () => guards.commands.records.filter((r) => r.url.endsWith("/observation-session"))
      .map((r) => JSON.parse(r.body!).action);
    expect(actions()).toEqual([]);
    await page.getByRole("button", { name: "Start continuous capture" }).click();
    await expect(page.getByText(/Last pass · 0 event observations · 0 spot · 0 gaps/)).toBeVisible();
    await expect.poll(() => actions().filter((a) => a === "step").length).toBeGreaterThan(1);
    await page.getByRole("button", { name: "Stop capture", exact: true }).click();
    await expect.poll(() => actions().at(-1)).toBe("stop");
    expect(actions().filter((a) => a === "start").length).toBe(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
