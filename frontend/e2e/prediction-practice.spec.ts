import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("compare offline example packs through the local replay engine without arming", async ({ journey }) => {
  const { page } = journey;
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ status: 503, json: {} }));
  const posts: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && path.startsWith("/api/v1/prediction-")) posts.push(path);
  });
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await page.getByText("Try an offline replay", { exact: true }).click();
  await expect(page.getByText("Fixture · Synthetic rain market")).toBeVisible();
  expect(posts).toEqual([]);
  await page.getByRole("button", { name: "Compare example strategies" }).click();
  const report = page.getByRole("region", { name: "Replay result" });
  await expect(report.getByRole("row", { name: /Net P&L/ })).toContainText("-0.995");
  await expect(report.getByRole("row", { name: /Final position/ })).toContainText("Settled · payout 0");
  const slider = report.getByRole("slider");
  await slider.press("ArrowRight");
  await slider.press("ArrowRight");
  await expect(report.locator("figure")).toContainText("filled 2 of 2");
  await expect(report.locator("figure")).toContainText("ask above threshold");
  expect(posts).toEqual(["/api/v1/prediction-replay", "/api/v1/prediction-replay"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  journey.assertGuards();
});
