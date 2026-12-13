import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

test("a shared basket shows measured drift after trading and under freeze", async ({ journey }) => {
  const { page, workstation } = journey;
  const source = runGuardedCli(["-c", [
    "import json",
    "from tests.test_basket import basket, recording",
    "print(json.dumps([basket(), recording()]))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(source.status, source.stderr).toBe(0);
  const [pack, tape] = JSON.parse(source.stdout);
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
  await expect(panel).toContainText("Inside the drift band");
  await expect(panel).toContainText("4 simulated fills");
  await expect(panel).toContainText("Target 50%");
  await page.setViewportSize({ width: 390, height: 844 });
  await input.fill(JSON.stringify({ ...tape, frozen_ms: [14400000] }));
  await expect(panel).not.toContainText("Inside the drift band");
  await replay.click();
  await expect(panel).toContainText("Outside the drift band");
  await expect(panel).toContainText("Bar 4 · frozen");
  await expect(panel).toContainText("3 simulated fills");
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
