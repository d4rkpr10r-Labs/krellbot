import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";

test("Run opens the first differing ETH decision with inspectable evidence", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_paper_vs_replay_attribution import J10_ROWS, _eth_engine_run, _store_dataset
home = Path(os.environ["KRELLBOT_HOME"])
_eth_engine_run(home)
_store_dataset(home, J10_ROWS)
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await page.addInitScript(() => localStorage.setItem("krellbot.run.mode.v1", '{"mode":"advanced"}'));
  await page.goto(workstation.baseURL.replace(/\/$/, "") + "/?view=workstation");
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Why different?" }).click({ timeout: 5000 });
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await expect(panel).toContainText("23 matching decisions");
  await expect(panel).toContainText("3403.11");
  await expect(panel).toContainText("3059.98");
  for (const name of ["Journal", "Rule", "Trigger", "Fill"]) {
    const link = panel.getByRole("link", { name, exact: true });
    await link.click();
    const target = await link.getAttribute("href");
    await expect(page.locator(target!)).toBeVisible();
    await expect(page.locator(target!)).toContainText(name);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await page.reload();
  await journey.waitForSessionReady(page);
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await panel.getByRole("link", { name: "Journal", exact: true }).click();
  await panel.getByRole("link", { name: "Rule", exact: true }).click();
  await panel.getByLabel("Inspect bar").selectOption("11");
  await page.goBack();
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible({ timeout: 5000 });
  await panel.getByRole("button", { name: "First difference" }).click();
  await panel.getByLabel("Inspect bar").selectOption("4");
  expect(new URL(page.url()).hash).toBe("");
  await expect(panel).toContainText("3048.51");
  await expect(panel).toContainText("3051.5650200");
  await panel.getByRole("button", { name: "First difference" }).click();
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  journey.assertGuards();
});
