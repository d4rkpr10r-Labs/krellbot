import {test, expect, runGuardedCli} from "./journey-harness/journey-harness";
import {chooseAdvancedRunMode, clickNav} from "../journeys/helpers/journey-steps";

test("two-sided quotes replay over recorded books on a phone, with a partial fill and a freeze", async ({journey}) => {
  const {page, workstation} = journey;
  // Seven Coinbase books written by the real recorder through a fake public read: nothing is fetched.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "import pytest",
    "from krellbot.application.spot_capture import SpotCaptureService",
    "from tests.test_maker_quote_lifecycle import LIFECYCLE, record",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "SpotCaptureService(home).watch('coinbase', 'ETH-USD', True)",
    "record(home, pytest.MonkeyPatch(), LIFECYCLE)",
  ].join("\n")], {home: workstation.homeDir, commandLog: workstation.commandLog});
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.setViewportSize({width: 390, height: 844});
  await page.getByText("Spot order books", {exact: true}).click();
  await page.getByText("Record watched pairs", {exact: true}).click();
  await page.getByText("Replay two-sided quotes", {exact: true}).click();
  // The innermost disclosure that holds the replay.
  const replay = page.locator("details").filter({hasText: "Replay two-sided quotes"}).last();
  await replay.getByLabel("First book sequence").fill("1");
  await replay.getByLabel("Starting units").fill("1");
  await replay.getByLabel("Units per quote").fill("2");
  await replay.getByLabel("Reprice threshold (bps)").fill("1000");
  await replay.getByRole("button", {name: "Replay quotes"}).click();
  await expect(replay.getByRole("status")).toHaveText(
    "19 order events · 3 simulated fills · Simulated, not your paper wallet",
  );
  await expect(replay.getByRole("region", {name: "Simulated order events"})).toContainText("Partly filled");
  await expect(replay.getByRole("region", {name: "Simulated fills"})).toContainText(
    "1.50000000 at 100 · 0.50000000 at 99",
  );
  await expect(replay.getByRole("button", {name: "Download replay"})).toBeVisible();
  // Tables scroll inside their own regions: neither the panel nor the page scrolls sideways.
  expect(await replay.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await replay.getByLabel("Frozen book sequences (optional)").fill("5, 6");
  await replay.getByRole("button", {name: "Replay quotes"}).click();
  await expect(replay.getByRole("status")).toHaveText(
    "13 order events · 2 simulated fills · Simulated, not your paper wallet",
  );
  await expect(replay.getByRole("region", {name: "Simulated order events"})).toContainText("Cancelled: bids frozen");
  journey.assertGuards();
});
