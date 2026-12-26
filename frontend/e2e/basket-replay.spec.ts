import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

test("a saved shared basket replays inside its band, then outside it under a freeze on a phone", async ({ journey }) => {
  const { page, workstation } = journey;
  const source = runGuardedCli(["-c", [
    "import json",
    "from tests.test_basket_replay import HOUR, basket, recording",
    "frozen = {**recording(), 'frozen_ms': [4 * HOUR]}",
    "print(json.dumps([basket(), recording(), frozen]))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(source.status, source.stderr).toBe(0);
  const [pack, tape, frozen] = JSON.parse(source.stdout);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await page.getByRole("button", { name: "Create new owned strategy", exact: true }).click();
  await (await openTechnicalJson(page)).fill(JSON.stringify(pack));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  const panel = page.getByRole("region", { name: "Basket replay", exact: true });
  const input = panel.getByLabel("Recording JSON");
  const replay = panel.getByRole("button", { name: "Replay basket" });
  await input.fill(JSON.stringify(tape));
  await replay.click();
  await expect(panel.getByRole("status")).toHaveText("4 simulated fills · Inside the drift band at the last close");
  await expect(panel).toContainText("Simulated on this recording. Not market performance.");
  await expect(panel).toContainText("Target 50%");
  await expect(panel).toContainText("Remaining cash 298.72382736760 USD");
  await page.setViewportSize({ width: 390, height: 844 });
  await input.fill(JSON.stringify(frozen));
  await expect(panel).not.toContainText("Inside the drift band");
  await replay.click();
  await expect(panel.getByRole("status")).toHaveText("3 simulated fills · Outside the drift band at the last close");
  await expect(panel).toContainText("Bar 4 · Entry signal · Frozen: a purchase was refused");
  await panel.getByText("SHA-256 digests").click();
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  for (const target of [replay, panel.getByRole("button", { name: "Download basket result" })])
    expect((await target.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
