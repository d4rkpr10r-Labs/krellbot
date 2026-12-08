/**
 * The stopped note takes focus after the panel's own Stop only if the Stop
 * interaction still holds it when the answer arrives (Chromium, real
 * workstation). Opening the header's More menu while Stop is answered keeps
 * the menu open and focus on its toggle; focus moved to another control and
 * then to the page's background stays off the note; with nothing moved, focus
 * goes to the note. Stop is answered in two steps, the stop itself and then the
 * reads that word the note, and each is held in turn: the installed-preview
 * smoke opens More between them.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import {
  chooseAdvancedRunMode,
  clickNav,
  walkFirstRunWizardToWin,
} from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const VIEWPORT = { width: 1440, height: 900 } as const;

type Held = "stop" | "reads";

/**
 * Hold ``held``'s requests from now until ``release``. ``reached`` settles
 * once the first is held. A held request then goes on through the
 * harness's own routes.
 */
async function holdStopAnswer(page: Page, held: Held) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let reachedNow!: () => void;
  const reached = new Promise<void>((resolve) => {
    reachedNow = resolve;
  });
  const url = held === "stop" ? "**/api/v1/commands" : "**/api/v1/paper/left-in-place";
  await page.route(url, async (route) => {
    const request = route.request();
    const isStop = request.method() === "POST" && (request.postData() ?? "").includes('"paper.disarm"');
    if (held === "reads" || isStop) {
      reachedNow();
      await gate;
    }
    await route.fallback();
  });
  return { reached, release: () => release() };
}

async function openRunWithPaperRunGoing(journey: {
  page: Page;
  workstation: { baseURL: string };
  waitForSessionReady: (page: Page) => Promise<void>;
}): Promise<Page> {
  const page = journey.page;
  await chooseAdvancedRunMode(page);
  await page.setViewportSize(VIEWPORT);
  await page.goto(journey.workstation.baseURL);
  await walkFirstRunWizardToWin(page);
  await page.getByTestId("first-run-wizard-primary").click();
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await expect(page.getByRole("button", { name: "Stop paper run", exact: true })).toBeVisible({
    timeout: 20_000,
  });
  return page;
}

for (const held of ["stop", "reads"] as const) {
  test(`More opened while Stop's ${held} answer is held stays open, with focus on its toggle`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey);
    const navigation = page.getByTestId("kbot-nav");
    const toggle = navigation.getByTestId("kbot-nav-more-toggle");
    const menu = navigation.getByTestId("kbot-nav-more");
    const answer = await holdStopAnswer(page, held);

    await page.getByRole("button", { name: "Stop paper run", exact: true }).click();
    await answer.reached;
    if (held === "reads") {
      // Where the installed-preview smoke opens More: the stop is confirmed.
      await expect(page.getByTestId("paper-status-empty")).toBeVisible();
    }
    await toggle.click();
    await expect(menu).toBeVisible();
    await expect(toggle).toBeFocused();
    answer.release();

    const note = page.getByTestId("paper-status-stopped-note");
    await expect(note).toBeVisible();
    await expect(note).toHaveAttribute("role", "status");
    await expect(note).toContainText(/^Stopped /);
    await expect(note).not.toBeFocused();
    await expect(menu).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(toggle).toBeFocused();

    // The menu still works: a destination is one press away.
    const research = navigation.locator('[data-view="research"]');
    await research.click();
    await expect(research).toHaveAttribute("aria-pressed", "true");
  });

  test(`focus moved to Settings and then to the page while Stop's ${held} answer is held stays off the note`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey);
    const settings = page.getByTestId("kbot-nav").getByRole("button", { name: "Settings", exact: true });
    const answer = await holdStopAnswer(page, held);

    await page.getByRole("button", { name: "Stop paper run", exact: true }).click();
    await answer.reached;
    await settings.focus();
    await expect(settings).toBeFocused();
    // A click on the page's background, not a control: focus leaves Settings
    // for the page itself.
    await page.mouse.click(VIEWPORT.width - 4, VIEWPORT.height - 4);
    await expect.poll(() => page.evaluate(() => document.activeElement === document.body)).toBe(true);
    answer.release();

    const note = page.getByTestId("paper-status-stopped-note");
    await expect(note).toBeVisible();
    await expect(note).toContainText(/^Stopped /);
    await expect(note).not.toBeFocused();
    expect(await page.evaluate(() => document.activeElement === document.body)).toBe(true);
  });

  test(`with nothing moved while Stop's ${held} answer is held, focus goes to the stopped note`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey);
    const answer = await holdStopAnswer(page, held);

    await page.getByRole("button", { name: "Stop paper run", exact: true }).click();
    await answer.reached;
    answer.release();

    const note = page.getByTestId("paper-status-stopped-note");
    await expect(note).toBeVisible();
    await expect(note).toContainText(/^Stopped /);
    await expect(note).toBeFocused();
    await expect(page.getByTestId("kbot-nav").getByTestId("kbot-nav-more")).toBeHidden();
  });
}
