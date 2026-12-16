import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

test("isolated margin shows the recorded carry and uncovered liquidation loss", async ({ journey }) => {
  const { page, workstation } = journey;
  const source = runGuardedCli(["-c", [
    "import json",
    "from tests.test_margin_replay import pack, tape",
    "print(json.dumps([pack(), tape()]))",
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
  const panel = page.getByRole("region", { name: "Margin replay", exact: true });
  const input = panel.getByLabel("Recording JSON");
  const replay = panel.getByRole("button", { name: "Replay margin" });
  await input.fill(JSON.stringify(tape));
  await replay.click();
  await expect(panel).toContainText("Signed quantity -20");
  await expect(panel).toContainText("Liquidation mark 119");
  await expect(panel).toContainText("Net carry 4");
  await page.setViewportSize({ width: 390, height: 844 });
  tape.marks[3].high = "130";
  await input.fill(JSON.stringify(tape));
  await expect(panel).not.toContainText("Signed quantity -20");
  await replay.click();
  await expect(panel).toContainText("Liquidated");
  await expect(panel).toContainText("Uncovered deficit 104.5");
  await expect(panel).toContainText("2 simulated fills");
  await expect(panel).not.toContainText("undefined");
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
