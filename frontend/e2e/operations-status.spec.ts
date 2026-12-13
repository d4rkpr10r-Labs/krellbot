import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test(`Operations pushes paper health and freeze state at ${width}px`, async ({ journey }) => {
    const { page } = journey;
    await page.setViewportSize({ width, height: 900 });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    const streams: string[] = [];
    page.on("response", response => {
      if (response.url().endsWith("/api/v1/operations/status/events"))
        streams.push(response.headers()["content-type"]);
    });
    await clickNav(page, "Operations");
    const health = page.getByTestId("ops-paper-health");
    await expect(health).toContainText("Updates connected");
    await expect(health).toContainText("2 event checks per tick");
    await expect(health).toContainText("No armed spot runs");
    await expect(health).toContainText("Schedule");
    await expect(health).toContainText("Last check");
    await expect(health).toContainText("Entry freeze off");
    await page.getByTestId("ops-kill-reason").fill("synthetic paper status");
    await page.getByTestId("ops-kill-engage").click();
    await expect(health).toContainText("New entries frozen");
    await page.getByTestId("ops-kill-release").click();
    await expect(health).toContainText("Entry freeze off");
    expect(streams).toHaveLength(1);
    expect(streams[0]).toContain("text/event-stream");
    expect(await health.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  });
}
