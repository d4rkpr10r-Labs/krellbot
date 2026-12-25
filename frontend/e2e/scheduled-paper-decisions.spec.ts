import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

test("Why different? on a recurring-buy plan lists what each bar's receipt says, filtered by reason", async ({ journey }) => {
  const { page, workstation } = journey;
  // The engine's own paper ticks of a recurring ETH plan over the 24 synthetic bars, new buys paused on bar 6.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_scheduled_decisions import _scheduled_eth_run",
    "_scheduled_eth_run(Path(os.environ['KRELLBOT_HOME']))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  const panel = page.getByRole("region", { name: "Scheduled buys" });
  await expect(panel.getByRole("heading", { name: "Scheduled buys, bar by bar" })).toBeVisible();
  await expect(panel).toContainText("A replay comparison is not available for a scheduled (recurring-buy) plan");
  await expect(panel).toContainText("simulated on this machine: not live results and not market performance");
  await expect(panel).toContainText("24 bars evaluated since this run was armed: 2 bought, 0 sold, 20 waited, 2 blocked, 0 unknown.");
  // No replay is claimed: no decision is compared and no strategy is called invalid.
  await expect(page.getByRole("region", { name: "Paper and replay" })).toHaveCount(0);
  await expect(panel).not.toContainText(/invalid/i);
  const bars = panel.getByRole("list", { name: "Bars on this page" });
  await expect(bars.getByRole("listitem").filter({ hasText: "Bar 6 · Blocked · Paused" }))
    .toContainText("New buys were paused, or a pause changed while this bar was decided, so the plan bought nothing.");
  await expect(bars.getByRole("listitem").filter({ hasText: "Bar 4 · Bought · Filled" })).toContainText("Plan budget used 50 of 200");
  await expect(bars.getByRole("listitem").filter({ hasText: "Bar 10 · Blocked · Protection" })).toContainText("Sold by the stop");
  const reason = panel.getByLabel("Reason");
  await reason.selectOption("paused");
  await expect(panel).toContainText("Showing bars 1–1 of 1 with this reason, of 24.");
  await expect(bars.getByRole("listitem")).toHaveCount(1);
  await page.setViewportSize({ width: 390, height: 844 });
  // The list wraps inside the panel: the page itself never scrolls sideways.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  const control = await reason.boundingBox();
  expect(control!.height).toBeGreaterThanOrEqual(44);
  await reason.focus();
  await expect(reason).toBeFocused();
  journey.assertGuards();
});
