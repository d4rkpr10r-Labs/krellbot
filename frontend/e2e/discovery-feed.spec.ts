import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test(`watchlist discovery replays the displayed books at ${width}px`, async ({journey}) => {
    const {page,workstation} = journey;
    // Two fixture captures of one saved Kalshi contract, 17 and 2 seconds ago. The YES bid falls 12 points and the ask 20.
    const seed = runGuardedCli(["-c", [
      "import os, time",
      "from pathlib import Path",
      "from tests import test_observation_capture as capture, test_prediction_discovery as feed",
      "feed.NOW = capture.NOW = time.time_ns() // 1000000 - 17000",
      "feed.quotes(Path(os.environ['KRELLBOT_HOME']), (feed.NOW, '0.40', '0.50'), (feed.NOW + 15000, '0.28', '0.30'))",
    ].join("\n")], {home:workstation.homeDir, commandLog:workstation.commandLog});
    expect(seed.status,seed.stderr).toBe(0);
    await page.setViewportSize({width, height:900});
    // The separate catalogue opens with Markets. Only the local feed and trial use the real API here.
    await page.route("**/api/v1/markets/prediction**", route => route.fulfill({
      json:{origin:"Fixture", observed_at_ms:Date.now(), stale:false, markets:[], next_cursor:null},
    }));
    const discovery: string[] = [];
    page.on("request", request => {
      if (new URL(request.url()).pathname.startsWith("/api/v1/prediction-discovery")) discovery.push(request.method());
    });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    const panel = page.getByRole("region",{name:"Discovery feed"});
    await expect(panel.getByRole("button",{name:"Read watchlist feed"})).toBeVisible();
    expect(discovery, "opening Markets reads nothing for discovery").toEqual([]);
    await panel.getByRole("button",{name:"Read watchlist feed"}).click();
    await expect(panel).toContainText("YES bid and ask both fell by at least 12 percentage points");
    await expect(panel).toContainText("YES bid 0.4 to 0.28 · ask 0.5 to 0.3");
    await expect(panel).toContainText("Opened in the past 24 hours");
    await expect(panel).toContainText("Closes in the next 24 hours");
    const trial = panel.getByRole("button",{name:"Try on paper"});
    await trial.focus();
    await page.keyboard.press("Enter");
    await expect(panel.getByRole("heading",{name:"Isolated replay · 2 observations"})).toBeFocused();
    await expect(panel).toContainText("Waiting for a later book");
    await expect(panel).toContainText("Simulated cash 10 · Fees 0");
    await expect(panel).toContainText("Ordered decision digest");
    expect(discovery).toEqual(["GET", "POST"]);
    expect(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    journey.assertGuards();
  });
}
