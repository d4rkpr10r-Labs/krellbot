import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

test("a reopened development result can compare five verified saved revisions", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_revision_comparison import seed
app, auth, submit, jobs = seed(Path(os.environ["KRELLBOT_HOME"]))
print(jobs[0])
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  const id = seed.stdout.trim().split("\n").at(-1)!;
  await workstation.restartSameHome();
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Jobs", exact: true }).click();
  const row = page.getByTestId("job-row").filter({ hasText: id });
  await row.focus({ timeout: 5000 });
  await page.keyboard.press("Enter");
  await waitForResearchResult(page);
  await page.getByRole("button", { name: "Compare saved revisions" }).click();
  const panel = page.getByRole("region", { name: "Revision comparison" }).filter({ has: page.getByRole("table") });
  await expect(panel.getByRole("columnheader")).toHaveCount(6, { timeout: 5000 });
  await expect(panel).toContainText("5 of 5 comparable revisions");
  await expect(panel).toContainText("Starting cash 10000");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  journey.assertGuards();
});
