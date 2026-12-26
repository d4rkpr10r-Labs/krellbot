import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

// KRELL-SIGNAL-20261010: real guarded backend, fresh synthetic home, no owner state.
// The terminal worker runs once in offline mode, so it reads nothing from any provider.
for (const width of [390, 1440]) {
  test(`Operations shows the last capture pass apart from the automatic checks at ${width}px`, async ({ journey }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Operations");

    const health = page.getByTestId("ops-paper-health");
    const capture = page.getByTestId("ops-capture");
    await expect(page.getByTestId("ops-health-connection")).toHaveText("Live");
    await expect(capture.getByRole("heading", { name: "Continuous capture" })).toBeVisible();
    await expect(capture).toContainText("No readable record of a capture pass, so whether capture goes on is unknown.");
    const schedule = (await health.getByText(/Automatic checks/).textContent())!.replace(/^Read at .*?\. /, "");

    const pass = runGuardedCli(
      ["-m", "krellbot.application.observation_scheduler", "--once", "--kalshi-reads", "4", "--polymarket-reads", "6"],
      { home: workstation.homeDir, commandLog: workstation.commandLog, env: { KRELLBOT_PREDICTIONS_OFFLINE: "1" } },
    );
    expect(pass.status, pass.stdout + pass.stderr).toBe(0);
    expect(JSON.parse(pass.stdout)).toEqual({ runs: [], offline: true });

    // The next push carries the record. The automatic checks read as they did before it.
    await expect(capture).toContainText("Last seen: a single pass of the terminal worker at");
    await expect(capture).toContainText("Offline sample mode was on, so that pass captured nothing.");
    await expect(capture).toContainText("4 requests a second to Kalshi and 6 to Polymarket, and no spot books.");
    await expect(capture).not.toContainText(/running|still due/);
    await expect(health).toContainText(schedule);
    await expect(health).not.toContainText(/capture|Last seen/i);
    await expect(page.getByTestId("ops-health-connection")).toHaveText("Live");

    expect(await capture.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
