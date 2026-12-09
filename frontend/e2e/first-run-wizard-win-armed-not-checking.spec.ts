/**
 * With the hourly check off (a fresh home installs none), the wizard's last
 * step and Home say the new paper run is armed, not checking automatically,
 * and show where to turn the check on. Nothing claims a check or a trade.
 *
 * At 1440×900 and 390×844 the win step keeps its frame with the note
 * present: nothing has scrolled and Open Krellbot is wholly on screen and
 * uncovered. Home then reads "Armed: Dual moving average" with the same
 * note and its "Turn on the hourly check" action.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";

test.use({ wizardColdOpen: "fresh" });

const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const;

/** The note's one action, a link or a button named "Turn on the hourly check". */
function hourlyCheckAction(note: Locator): Locator {
  const name = "Turn on the hourly check";
  return note.getByRole("link", { name }).or(note.getByRole("button", { name }));
}

async function settle(page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    });
  });
  // Let the step's enter motion finish before measuring.
  await page.waitForTimeout(250);
}

async function expectStep(page: Page, step: string): Promise<void> {
  const wizard = page.getByTestId("first-run-wizard");
  const error = page.locator(
    '[data-testid="first-run-wizard-choose-error"], [data-testid="first-run-wizard-arm-error"]',
  );
  await expect
    .poll(
      async () => {
        if ((await error.count()) > 0) {
          return `error:${await error.first().innerText()}`;
        }
        return (await wizard.getAttribute("data-wizard-step")) ?? "";
      },
      { timeout: 20_000 },
    )
    .toBe(step);
}

for (const viewport of VIEWPORTS) {
  test(`at ${viewport.width}×${viewport.height} the win step and Home say the run is armed, not checking automatically, with Open Krellbot on screen`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize(viewport);
    await page.goto(journey.workstation.baseURL);

    await expectStep(page, "welcome");
    await page.getByTestId("first-run-wizard-primary").click();
    await expectStep(page, "choose");
    await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
    await expectStep(page, "start_paper");
    await page.getByTestId("first-run-wizard-primary").click();
    await expectStep(page, "status");
    await expect(page.getByTestId("first-run-wizard-sentence")).toHaveText(
      "Armed on paper, not checking automatically.",
    );
    await page.getByTestId("first-run-wizard-primary").click();
    await expectStep(page, "win");

    const wizard = page.getByTestId("first-run-wizard");
    await expect(page.getByTestId("first-run-wizard-sentence")).toHaveText(
      "You’re set. Here’s your workspace.",
    );
    await expect(page.getByTestId("first-run-wizard-recap")).toHaveText(
      "Dual moving average is armed on paper for BTC/USD on Kraken, not checking automatically.",
    );
    const note = wizard.getByTestId("paper-nothing-checks-run");
    await expect(note).toContainText("Nothing checks this run automatically yet.");
    await expect(hourlyCheckAction(note)).toBeVisible();
    await expect(wizard).not.toContainText("is paper trading");

    await settle(page);
    const open = page.getByTestId("first-run-wizard-primary");
    await expect(open).toHaveText("Open Krellbot");
    const scrolled = await page.evaluate(() => ({
      window: window.scrollY,
      overlay:
        document.querySelector<HTMLElement>('[data-testid="first-run-wizard"]')?.scrollTop ?? -1,
    }));
    expect(scrolled, "nothing has scrolled on the win step").toEqual({ window: 0, overlay: 0 });
    await expect(open, "Open Krellbot is wholly on screen without scrolling").toBeInViewport({
      ratio: 1,
    });
    const hit = await open.evaluate((button) => {
      const r = button.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return top !== null && button.contains(top);
    });
    expect(hit, "nothing covers Open Krellbot").toBe(true);

    await open.click();
    await journey.waitForSessionReady(page);
    const home = page.getByTestId("app-home-active-paper");
    await expect(home).toContainText("Armed: Dual moving average", { timeout: 15_000 });
    await expect(home).toContainText("Armed on paper, not checking automatically.");
    await expect(home).not.toContainText("Waiting");
    await expect(hourlyCheckAction(home.getByTestId("paper-nothing-checks-run"))).toBeVisible();
  });
}
