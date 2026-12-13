import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test(`watchlist discovery replays the displayed books at ${width}px`, async ({journey}) => {
    const {page,workstation} = journey;
    const seed = runGuardedCli(["-c", [
      "import os, time",
      "from pathlib import Path",
      "from tests import test_observation_capture as capture, test_prediction_discovery as feed",
      "feed.NOW = capture.NOW = time.time_ns() // 1000000 - 17000",
      "feed.read_pair(Path(os.environ['KRELLBOT_HOME']))",
    ].join("\n")], {home:workstation.homeDir, commandLog:workstation.commandLog});
    expect(seed.status,seed.stderr).toBe(0);
    await page.setViewportSize({width, height:900});
    // The separate catalogue opens with Markets. Only the local feed and trial use the real API here.
    await page.route("**/api/v1/markets/prediction**", route => route.fulfill({
      json:{origin:"Fixture", observed_at_ms:Date.now(), stale:false, markets:[], next_cursor:null},
    }));
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    const panel = page.getByRole("region",{name:"Discovery feed"});
    await panel.getByRole("button",{name:"Read watchlist feed"}).click();
    await expect(panel).toContainText("YES midpoint moved -16 percentage points");
    await expect(panel).toContainText("Opened in the past 24 hours");
    await expect(panel).toContainText("Closes in the next 24 hours");
    await panel.getByRole("button",{name:"Try on paper"}).click();
    await expect(panel).toContainText("2 observations");
    await expect(panel).toContainText("Waiting for a later book");
    await expect(panel).toContainText("Ordered decision digest");
    expect(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    journey.assertGuards();
  });
}
