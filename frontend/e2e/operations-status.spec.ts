import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

// KRELL-SIGNAL-20261010: real guarded backend, fresh synthetic home, no owner state.
for (const width of [390, 1440]) {
  test(`Operations pushes paper run health and the freeze over one stream at ${width}px`, async ({ journey }) => {
    const { page } = journey;
    await page.setViewportSize({ width, height: 900 });
    // Read the pushes as the browser receives them, from the one stream the page opens.
    const frames: { frozen: boolean; schedule: { capacity: number } }[] = [];
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("Network.enable");
    cdp.on("Network.eventSourceMessageReceived", (message) => {
      if (message.eventName === "status") frames.push(JSON.parse(message.data));
    });
    const streams: string[] = [];
    page.on("response", (response) => {
      if (response.url().endsWith("/api/v1/operations/status/events"))
        streams.push(response.headers()["content-type"] ?? "");
    });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Operations");

    const health = page.getByTestId("ops-paper-health");
    await expect(page.getByTestId("ops-health-connection")).toHaveText("Live");
    await expect(health).toContainText("Read at");
    await expect(health).toContainText("No paper spot runs.");
    await expect(health).toContainText("No paper event runs.");
    await expect(health.getByRole("status")).toHaveText("");
    expect(frames[0]).toMatchObject({ frozen: false, schedule: { capacity: 2 } });

    await page.getByTestId("ops-kill-reason").fill("synthetic paper status");
    await page.getByTestId("ops-kill-engage").click();
    await expect.poll(() => frames.some((frame) => frame.frozen)).toBe(true);
    await expect(page.getByTestId("ops-kill-state")).toContainText("engaged");
    const frozenAt = frames.findIndex((frame) => frame.frozen);
    await page.getByTestId("ops-kill-release").click();
    await expect.poll(() => frames.slice(frozenAt).some((frame) => !frame.frozen)).toBe(true);
    await expect(page.getByTestId("ops-kill-state")).toHaveText("Kill switch: released");

    expect(streams).toHaveLength(1);
    expect(streams[0]).toContain("text/event-stream");
    expect(await health.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}
