/**
 * Krell is the one guide (M41.1): while the setup tour runs, Krell's
 * welcome says "Tour in progress" in place of its Take the tour and Skip
 * row, so two guides never ask for attention at once. Rendered at
 * 1440×900 and 390×844 against the real guarded workstation; no model is
 * connected and nothing leaves loopback.
 */
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const viewport of [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const) {
  test(`Krell's welcome says the tour is in progress at ${viewport.name}`, async ({ journey }) => {
    const page = journey.page;
    await page.context().addInitScript(() => {
      try {
        window.localStorage.setItem(
          "krellbot.home.setupTour",
          JSON.stringify({ status: "active", stepId: "workspace" }),
        );
      } catch {
        // Best-effort seed only.
      }
    });
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    // Opened from the nav: a deep link to Krell can read before the session is ready (PARKING.md).
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Krell");

    const welcome = page.getByTestId("krell-view").getByTestId("krell-welcome");
    await expect(welcome).toBeVisible();
    await expect(welcome.getByTestId("krell-welcome-tour-in-progress")).toHaveText("Tour in progress");
    await expect(welcome.getByRole("button", { name: "Take the tour", exact: true })).toHaveCount(0);
    await expect(welcome.getByRole("button", { name: "Skip", exact: true })).toHaveCount(0);
    await expect(page.getByTestId("workspace-setup-tour")).toBeVisible();
    journey.assertGuards();
  });
}
