import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";

test("Run explains an actual paused entry without a stored replay dataset", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from krellbot.application.paper import PaperService
from tests.test_paper_vs_replay_attribution import HEADER, J10_ROWS, _arm_eth, _tick_engine
home = Path(os.environ["KRELLBOT_HOME"])
_arm_eth(home)
assert PaperService(home).pause_entries(venue="coinbase", pair="ETH-USD").ok
_tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await page.addInitScript(() => localStorage.setItem("krellbot.run.mode.v1", '{"mode":"advanced"}'));
  await page.goto(workstation.baseURL.replace(/\/$/, "") + "/?view=workstation");
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Why different?" }).click({ timeout: 5000 });
  await expect(page.getByText(/No dataset covers every bar/)).toBeVisible();
  await page.getByText(/Rejected decisions · 1 recorded/).click({timeout: 5000});
  await page.getByLabel("Refusal code").selectOption("entries_paused");
  await expect(page.getByText(/New buys were paused when this entry signal fired/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Paper and replay" })).toHaveCount(0);
  await expect(page.getByRole("button", {name:/Inspect bar/})).toHaveCount(0);
  journey.assertGuards();
});
