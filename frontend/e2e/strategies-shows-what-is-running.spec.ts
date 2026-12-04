/**
 * Strategies shows what is running (M46.A1), at 1440×900 and 390×844,
 * against the real guarded workstation. The first-run wizard arms the shipped
 * Dual moving average starter on Kraken, then Strategies opens on that
 * revision, read-only and "Running on paper", instead of an empty draft.
 * "Make an editable copy" opens a new unsaved draft; the running revision is
 * never edited. The run is a paper run on this computer.
 */
import { test, expect } from "./journey-harness/journey-harness";
import type { Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const SLUG = "starter-dual-ma-crossover";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

/** Arm the shipped starter on Kraken through the wizard, then leave it. */
async function armStarter(page: Page): Promise<void> {
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "welcome");
  await page.getByTestId("first-run-wizard-primary").click();
  await page.getByTestId("first-run-wizard-market").selectOption("kraken");
  await page.getByTestId(`first-run-wizard-use-${SLUG}`).click();
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "start_paper");
  await page.getByTestId("first-run-wizard-primary").click();
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "status");
  await page.getByRole("button", { name: "Looks good" }).click();
  await page.getByRole("button", { name: "Open Krellbot" }).click();
  await expect(page.getByTestId("first-run-wizard")).toHaveCount(0);
  // Before M41.1, Open Krellbot also starts the setup tour; its card would cover buttons on a phone.
  const skipTour = page.getByRole("button", { name: "Skip tour" });
  if (await skipTour.waitFor({ state: "visible", timeout: 2_000 }).then(() => true, () => false)) {
    await skipTour.click();
  }
}

for (const viewport of VIEWPORTS) {
  test(`Strategies opens the armed starter read-only at ${viewport.name}`, async ({ journey }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);

    await clickNav(page, "Strategies");
    const running = page.getByTestId("strategies-armed-revision");
    await expect(running).toBeVisible();
    await expect(page.getByTestId("strategies-armed-mode")).toHaveText("Running on paper");
    await expect(page.getByTestId("strategies-armed-name")).not.toHaveText("");
    await expect(running).toContainText("kraken · XXBTZUSD");
    const revisionId = (await page.getByTestId("strategies-armed-revision-id").textContent()) ?? "";
    expect(revisionId).not.toBe("");
    await expect(page.getByText("No saved revision yet — Save creates one.")).toHaveCount(0);
    await expect(running.getByRole("textbox")).toHaveCount(0);

    const json = page.getByTestId("strategies-armed-json");
    await expect(json).not.toHaveAttribute("open", /.*/);
    const summary = json.locator("summary");
    if (viewport.width <= 640) {
      const box = await summary.boundingBox();
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
    }
    await summary.click();
    await expect(json.locator("pre")).toContainText(`"id": "${SLUG}"`);
    await expectNoSidewaysScroll(page);

    await page.getByRole("button", { name: "Make an editable copy" }).click();
    await expect(running).toHaveCount(0);
    await expect(page.getByTestId("editor-copy-origin")).toHaveText(
      `Copy of the running revision ${revisionId} — unsaved draft; Save creates a new revision`,
    );
    await expectNoSidewaysScroll(page);
  });
}
