import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test("Operations keeps observer budgets distinct from hourly checks at " + width + "px", async ({ journey }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Operations");
    const panel = page.getByTestId("ops-paper-health");
    await expect(panel).toContainText("Observation worker status unknown");
    const single = runGuardedCli(["-c", [
      "import os",
      "os.environ['KRELLBOT_PREDICTIONS_OFFLINE'] = '1'",
      "from krellbot.application.observation_scheduler import main",
      "raise SystemExit(main(['--once', '--kalshi-reads', '4', '--polymarket-reads', '6']))",
    ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(single.status, single.stderr).toBe(0);
    await expect(panel).toContainText("Single pass");
    await expect(panel).toContainText("Offline");
    await expect(panel).toContainText("Kalshi 4");
    await expect(panel).toContainText("Polymarket 6");
    await expect(panel).toContainText("2 event checks per tick");
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    journey.assertGuards();
  });
}
