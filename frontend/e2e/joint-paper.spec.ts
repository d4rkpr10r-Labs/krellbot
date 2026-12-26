import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

const EXAMPLE = join(REPO_ROOT, "docs/examples/joint");

test("inspect, save and replay the documented joint pack in isolated paper without arming it", async ({ journey }) => {
  const { page } = journey;
  // Public catalogue only. The inspection, the draft and the replay use the real local routes.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ json: {
    origin: "Fixture", observed_at_ms: Date.now(), stale: false, markets: [], next_cursor: null,
  } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  const panel = page.getByRole("region", { name: "Joint BTC paper experiment" });
  await panel.getByRole("button", { name: "Joint BTC paper experiment" }).click();

  await panel.getByLabel("Joint pack file").setInputFiles(join(EXAMPLE, "pack.json"));
  await panel.getByRole("button", { name: "Inspect pack" }).click();
  const review = panel.getByRole("region", { name: "Review · example" });
  await expect(review.getByRole("heading", { level: 3 })).toBeFocused();
  await expect(review).toContainText("Synthetic BTC/USD test index");
  await panel.getByRole("button", { name: "Save as draft" }).click();
  await expect(panel.getByText("Saved as a draft. A joint pack never arms.")).toBeFocused();
  // Nothing here arms, deploys or opens the draft in Run.
  // A file field also has the button role, so count the buttons themselves.
  await expect(panel.locator("button")).toHaveText(["Joint BTC paper experiment", "Inspect pack", "Replay decision"]);
  await expect(panel.getByRole("link")).toHaveCount(0);

  const inputs = panel.getByLabel("Event recording and spot history");
  await inputs.setInputFiles(join(EXAMPLE, "inputs.json"));
  await panel.getByRole("button", { name: "Replay decision" }).click();
  const result = panel.getByRole("region", { name: "Paper decision · simulated" });
  await expect(result.getByRole("heading", { level: 3 })).toBeFocused();
  await expect(result).toContainText("Blended YES probability0.55");
  await expect(result).toContainText("buy yes 2 at 0.5 · fee 0.035");
  await expect(result).toContainText("Cash 5.165 · Fees 0.035 · Payout 2");
  expect(await panel.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);

  // Other inputs clear the receipt. The saved draft stays.
  await inputs.setInputFiles(join(EXAMPLE, "pack.json"));
  await expect(result).toHaveCount(0);
  await expect(panel.getByText("Saved as a draft. A joint pack never arms.")).toBeVisible();
  journey.assertGuards();
});
