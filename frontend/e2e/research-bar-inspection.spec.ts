import { test, expect } from "./journey-harness/journey-harness";
import {
  clickNav, openLibrary, pickStarter, runResearch, validateRevision, waitForResearchResult,
} from "../journeys/helpers/journey-steps";

test("exact bar details open by keyboard and touch without losing copyable prices", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await openLibrary(page);
  await pickStarter(page);
  await page.getByRole("button", { name: /^save$/i }).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await validateRevision(page, "validated");
  await clickNav(page, "Research");
  await runResearch(page, { dataset: workstation.editCsv, feeBps: "10", from: "1700000000000", to: "1701436400000" });
  await waitForResearchResult(page);

  const rows = page.getByTestId("research-trace-scroll").getByRole("button");
  await rows.first().press("Enter");
  const name = "Inspect bar and fills";
  const toggle = page.getByRole("button", { name });
  const region = page.getByRole("region", { name });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  const detail = page.getByTestId("research-bar-detail");
  await expect(detail.locator("time")).toHaveCount(0);
  await toggle.press("Enter");
  await expect(toggle).toBeFocused();
  await expect(region.locator("time")).toHaveText("2023-11-14T22:13:20.000Z");
  const price = region.getByText("101 USD", { exact: true });
  await expect(price).toBeVisible();
  await price.selectText();
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe("101 USD");

  await page.setViewportSize({ width: 390, height: 844 });
  await rows.nth(1).press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(detail.locator("time")).toHaveCount(0);
  // Keep the journey's guarded persistent context and send a native Chromium touch.
  const touch = await page.context().newCDPSession(page);
  await touch.send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await toggle.scrollIntoViewIfNeeded();
  const box = await toggle.boundingBox();
  if (!box) throw new Error("Missing bar inspection button");
  const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await touch.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [point] });
  await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await expect(region.locator("time")).toHaveText("2023-11-14T23:13:20.000Z");
  await expect(region.getByText("101 USD", { exact: true })).toHaveCount(0);
  expect(journey.guards.network.pageErrors).toEqual([]);
  journey.assertGuards();
});
