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
  await panel.getByRole("button", { name: "Rerun the other rule" }).click({ timeout: 5000 });
  const variants = panel.getByRole("region", { name: "Stop rule comparison" });
  await expect(variants).toContainText("First stop at replay index 11");
  await expect(variants).toContainText("First stop at replay index 10");
  await expect(variants).toContainText("3059.9892400");
  await expect(variants).toContainText("3403.11301269531268");
  await panel.getByRole("button", { name: /Paper.*stop change.*3403.11/ }).click();
  await expect(panel.getByLabel("Inspect bar")).toHaveValue("9");
  await expect(variants).toHaveCount(0);
  await panel.getByRole("button", { name: /Replay.*fill.*entry.*3051.5650200/ }).click();
  await expect(panel.getByLabel("Inspect bar")).toHaveValue("4");
  await panel.getByRole("button", { name: /Paper.*fill.*stop.*3059.98/ }).click();
  await expect(panel.getByLabel("Inspect bar")).toHaveValue("10");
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

test("Daily-loss hold records a refusal without claiming any paper fill", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_paper_vs_replay_attribution import J10_ROWS, _arm_eth, _store_dataset, _journal, _flat_until_entry
home = Path(os.environ["KRELLBOT_HOME"])
arm = _arm_eth(home)
_store_dataset(home, J10_ROWS)
_journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await page.addInitScript(() => localStorage.setItem("krellbot.run.mode.v1", '{"mode":"advanced"}'));
  await page.goto(workstation.baseURL.replace(/\/$/, "") + "/?view=workstation");
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Why different?" }).click({ timeout: 5000 });
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await panel.getByRole("button", { name: /Paper.*refusal.*daily loss limit/ }).click({ timeout: 5000 });
  await expect(panel.getByRole("heading", { name: "Bar 4 · A gate held the signal" })).toBeVisible();
  await expect(panel.getByRole("button", { name: /Paper.*fill/ })).toHaveCount(0);
  await expect(panel).toContainText("Paper · No recorded market order fill");
  await panel.getByText(/Rejected decisions/).click();
  await panel.getByLabel("Refusal direction").selectOption("exit");
  await expect(panel).toContainText("No recorded refusals match");
  await panel.getByLabel("Refusal direction").selectOption("entry");
  await panel.getByLabel("Refusal code").selectOption("daily_loss_limit");
  await panel.getByRole("combobox", { name: "Inspect bar", exact: true }).selectOption("0");
  await panel.getByRole("button", { name: "Inspect bar 4" }).click();
  await expect(panel.getByRole("heading", { name: "Bar 4 · A gate held the signal" })).toBeVisible();
  journey.assertGuards();
});

test("A restored backtest aligns on bar time with both paper and replay", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_synchronized_modes import _with_backtest
_with_backtest(Path(os.environ["KRELLBOT_HOME"]))
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await workstation.restartSameHome();
  await page.addInitScript(() => localStorage.setItem("krellbot.run.mode.v1", '{"mode":"advanced"}'));
  await page.goto(workstation.baseURL.replace(/\/$/, "") + "/?view=workstation");
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Why different?" }).click({ timeout: 5000 });
  const chart = page.getByRole("region", { name: "Synchronized modes" });
  const cursor = chart.getByRole("slider", { name: "Shared bar cursor" });
  await expect(cursor).toHaveValue("10", { timeout: 5000 });
  await cursor.press("ArrowRight");
  await expect(page.getByLabel("Inspect bar")).toHaveValue("11");
  await expect(chart).toContainText("stop");
  await page.getByLabel("Inspect bar").selectOption("5");
  await expect(cursor).toHaveValue("5");
  await expect(chart).toContainText("1.06858924");
  await expect(chart).toContainText("0.10685892");
  await expect(chart).toContainText("3051.5650200");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await chart.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  journey.assertGuards();
});

test("Strategy review records a decision and leaves the ETH paper run active", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_synchronized_modes import _with_backtest
_with_backtest(Path(os.environ["KRELLBOT_HOME"]))
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await workstation.restartSameHome();
  await page.addInitScript(() => localStorage.setItem("krellbot.run.mode.v1", '{"mode":"advanced"}'));
  await page.goto(workstation.baseURL.replace(/\/$/, "") + "/?view=workstation");
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Review strategy" }).click({ timeout: 5000 });
  const card = page.getByRole("region", { name: "Strategy review" });
  await expect(card).toContainText("Same decision 23");
  await card.getByLabel("Reason").fill("Verify stop assumptions.");
  await card.getByRole("button", { name: "Record retire" }).click();
  await expect(card).toContainText("Verify stop assumptions.");
  await page.reload();
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Review strategy" }).click();
  await expect(card).toContainText("Verify stop assumptions.");
  await expect(page.getByRole("button", { name: "Stop paper run", exact: true })).toBeEnabled();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await card.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  journey.assertGuards();
});
