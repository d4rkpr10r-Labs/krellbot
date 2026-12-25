import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

// M35.5: the strategy review sits beside Why different? under Run's Advanced
// paper status. Every bar is synthetic fixture data and the backtest a replay
// of it: none of it is market performance.

test("A strategy review records a decision, keeps it across a reload and leaves the ETH paper run running", async ({
  journey,
}) => {
  const { page, workstation } = journey;
  // The engine's paper ticks over the 24 ETH bars, and one backtest of the same bars, kept on disk.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_synchronized_modes import _with_backtest",
    "_with_backtest(Path(os.environ['KRELLBOT_HOME']))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  // The workstation reads the stored job back as it starts.
  await workstation.restartSameHome();
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  const toggle = page.getByRole("button", { name: "Review strategy" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  const card = page.getByRole("region", { name: "Strategy review" });
  await expect(card.getByRole("heading", { name: "Expected · backtest" })).toBeVisible();
  await expect(card.getByRole("heading", { name: "Observed · paper run since it started" })).toBeVisible();
  await expect(card).toContainText("No statistical test applied.");
  await expect(card).toContainText("never market performance");
  await expect(card).toContainText("Same decision23");
  await expect(card).toContainText("Bars (UTC)");
  await expect(card).toContainText("24 paper ticks");
  await expect(card).toContainText("None recorded yet.");

  const reason = card.getByRole("textbox", { name: "Reason" });
  await reason.fill("Verify stop assumptions.");
  await card.getByRole("button", { name: "Record retire" }).click();
  await expect(card).toContainText("Decision recorded. The paper run is unchanged.");
  await expect(reason).toBeFocused();
  await expect(reason).toHaveValue("");
  const decisions = card.getByRole("heading", { name: "Decisions" }).locator("..");
  await expect(decisions).toContainText("Recorded: retire");
  await expect(decisions).toContainText("Verify stop assumptions.");
  // The reason never reaches the page address or the browser's storage.
  expect(page.url()).not.toContain("Verify");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })))
    .not.toContain("Verify");

  // The decision is kept on this computer; recording it changed nothing about the run.
  await page.reload();
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Review strategy" }).click();
  await expect(card).toContainText("Verify stop assumptions.");
  await expect(page.getByRole("button", { name: "Stop paper run", exact: true })).toBeEnabled();

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await card.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  for (const name of ["Review strategy", "Read again", "Record keep"]) {
    expect((await page.getByRole("button", { name, exact: true }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect((await card.getByRole("textbox", { name: "Reason" }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  journey.assertGuards();
});
