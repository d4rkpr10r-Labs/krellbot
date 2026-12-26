import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

test("Why different? without candles lists the blocks the paper journal recorded, and compares nothing", async ({ journey }) => {
  const { page, workstation } = journey;
  // The engine's own paper ticks over the 24 synthetic ETH bars, new buys paused on bar 4's entry signal, and no
  // stored dataset, so no replay can run.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_paper_vs_replay_attribution import _eth_engine_run",
    "_eth_engine_run(Path(os.environ['KRELLBOT_HOME']), paused=(4,))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  // The missing-data notice stays as it was; the panel's live region says the same words.
  await expect(page.locator('p[tabindex="-1"]', { hasText: /^Unavailable · No dataset covers every bar/ })).toBeVisible();
  await expect(page.locator(".kbot-replay-compare__said")).toHaveText(/^Unavailable · No dataset covers every bar/);
  const blocks = page.getByRole("region", { name: "Paper journal blocks" });
  await expect(blocks.getByRole("heading", { name: "Blocked entries and exits in the paper journal" })).toBeVisible();
  await expect(blocks).toContainText("simulated on this machine: not live results and not market performance");
  await expect(blocks).toContainText("No replay ran, so nothing here is compared.");
  await expect(blocks).toContainText("1 block on 1 bar, of the 24 bars this run recorded since it was armed. "
    + "Times are UTC.");
  const items = blocks.getByRole("list", { name: "Blocks on this page" }).getByRole("listitem");
  const paused = items.filter({ hasText: "Paper · Entry · entries paused" });
  await expect(paused).toHaveCount(1);
  await expect(paused).toContainText("New buys were paused (Pause new buys, or the hold after Close position).");
  await expect(paused).toContainText(/Candle opened Mar 2, (2026, )?4:00 AM UTC/);
  // Nothing is compared: no replay region, no bar to open, no class, no match or difference.
  await expect(page.getByRole("region", { name: "Paper and replay" })).toHaveCount(0);
  await expect(blocks.getByRole("button", { name: /Open bar/ })).toHaveCount(0);
  await expect(blocks.getByLabel("Source")).toHaveCount(0);
  await expect(blocks).not.toContainText(/Counted as|matching decisions|Same decision/);
  // By keyboard, one reason reads only the list again.
  const reason = blocks.getByLabel("Reason");
  await reason.focus();
  await reason.selectOption("entries_paused");
  await expect(items).toHaveCount(1);
  await expect(blocks).toContainText(/Showing blocks 1–1 of 1/);
  await expect(reason).toBeFocused();
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    // The list fits the screen at every width, and nothing scrolls sideways.
    expect(await blocks.evaluate(node =>
      node.scrollWidth <= node.clientWidth + 1 && node.getBoundingClientRect().right <= innerWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width <= 640) {
      for (const control of [reason, blocks.getByLabel("Decision")]) {
        expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }
    }
  }
  journey.assertGuards();
});

test("Why different? without candles says in one sentence why a locked holdout hides the journal's blocks", async ({ journey }) => {
  const { page, workstation } = journey;
  // The same run, with the strategy's holdout locked over bars 3 and 4.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock",
    "from tests.test_paper_vs_replay_attribution import ETH_BREAKOUT, J10_BARS, _eth_engine_run",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "_eth_engine_run(home, paused=(4,))",
    "key = HoldoutLockKey(strategy_id=ETH_BREAKOUT['id'], tf='1h', venue='coinbase', pair='ETH-USD')",
    "record_holdout_lock(home, key, holdout_from_ms=J10_BARS[3], holdout_to_ms=J10_BARS[4],",
    "                    locked_at='2026-03-01T00:00:00Z', job_id='fixture-job', run_id=None)",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  await expect(page.locator('p[tabindex="-1"]', { hasText: /^Unavailable · No dataset covers every bar/ })).toBeVisible();
  await expect(page.getByText("The paper journal's blocks are not listed: this strategy's locked holdout covers part "
    + "of this run.", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Paper journal blocks" })).toHaveCount(0);
  journey.assertGuards();
});
