import { readFileSync } from "node:fs";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, saveJson, validateRevision } from "../journeys/helpers/journey-steps";

test("a Bayesian development search records every chosen cost without changing the locked holdout", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import json, os
from pathlib import Path
from tests.test_research_sweep_trial_ledger import _inputs
from tests.test_research_walk_forward import _lock
from krellbot.research.holdout_locks import holdout_locks_path
home = Path(os.environ["KRELLBOT_HOME"])
csv, pack, stamps = _inputs(home)
_lock(home, stamps[22], stamps[23])
print(json.dumps([str(csv), pack.read_text(encoding="utf-8"), stamps, str(holdout_locks_path(home))]))
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  const [csv, pack, stamps, lockPath] = JSON.parse(seed.stdout.trim().split("\n").at(-1)!);
  const lock = readFileSync(lockPath, "utf8");
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await saveJson(page, pack);
  await validateRevision(page, "validated");
  await clickNav(page, "Research");
  await page.getByLabel(/dataset path/i).fill(csv);
  await page.locator("#kbot-research-from").fill(String(stamps[3]));
  await page.locator("#kbot-research-to").fill(String(stamps[21]));
  await page.getByTestId("research-sweep-disclosure-toggle").click();
  await page.getByLabel("Bayesian search").check();
  await page.getByLabel("Variant budget").fill("3");
  for (const fee of ["10", "15"]) {
    await page.locator("#kbot-research-sweep-fee").fill(fee);
    await page.locator("#kbot-research-sweep-slippage").fill("5");
    await page.getByTestId("research-sweep-add-scenario").click();
  }
  const [reply] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/sweep") && r.request().method() === "GET"),
    page.getByTestId("research-sweep-run").click(),
  ]);
  expect(reply.status()).toBe(200);
  const { sweep } = await reply.json();
  expect(sweep.holdout.status).toBe("not_scored");
  expect(sweep.holdout.reveal).toBeNull();
  expect(sweep.optimizer.proposals.map((p: { prior_scores: number }) => p.prior_scores)).toEqual([0, 1, 2]);
  expect(sweep.ledger).toHaveLength(6);
  await expect(page.getByTestId("research-sweep-holdout-words")).toContainText("No holdout was scored or revealed");
  await page.getByText(/3 of 9 variants proposed/).click();
  await expect(page.getByText(/2 prior scores/)).toBeVisible();
  await expect(page.getByTestId("research-sweep-trials").locator("tbody tr")).toHaveCount(6);
  expect(readFileSync(lockPath, "utf8")).toEqual(lock);
  journey.assertGuards();
});
