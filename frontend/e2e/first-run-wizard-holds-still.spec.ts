/**
 * The first-run wizard holds still and fits the screen.
 *
 * At 1440×900 and 390×844, walking the paper path (welcome, choose, start,
 * status, win):
 * - the wizard's card keeps one width and one height on every step, and the
 *   whole card sits inside the viewport;
 * - the status step's "Looks good" is on screen without any scrolling;
 * - Tab and Shift+Tab never move focus out of the wizard.
 *
 * The step's content scrolls inside the card. At 1440×900, 1280×800,
 * 390×844 and 1366×640, the status step's honesty line ("Paper results are
 * not evidence of live returns.") is in the body's visible area, clear of
 * any scroll cue, before anything has scrolled. A cue shows at the body's
 * edge only while more of the step is out of sight that way.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";

test.use({ wizardColdOpen: "fresh" });

const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const;

type CardBox = { step: string; x: number; y: number; width: number; height: number };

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

async function cardBox(page: Page, step: string): Promise<CardBox> {
  await settle(page);
  const box = await page.getByTestId("first-run-wizard-card").boundingBox();
  expect(box, `the wizard card renders on ${step}`).not.toBeNull();
  return { step, ...box! };
}

async function focusIsInsideWizard(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const wizard = document.querySelector('[data-testid="first-run-wizard"]');
    const active = document.activeElement;
    return (
      wizard !== null &&
      active !== null &&
      active !== document.body &&
      wizard.contains(active)
    );
  });
}

async function expectTabStaysInside(page: Page, step: string): Promise<void> {
  for (const key of ["Tab", "Shift+Tab"] as const) {
    for (let press = 1; press <= 8; press += 1) {
      await page.keyboard.press(key);
      expect(
        await focusIsInsideWizard(page),
        `${key} press ${press} on ${step} keeps focus inside the wizard`,
      ).toBe(true);
    }
  }
}

const STATUS_VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
  { width: 1366, height: 640 },
] as const;

/**
 * Settle, then expect each edge's cue to show exactly while more of the
 * step is out of sight past that edge. Returns whether the body overflows.
 */
async function expectCueOnlyWhileOverflowing(page: Page, where: string): Promise<boolean> {
  await settle(page);
  const out = await page.getByTestId("first-run-wizard-body").evaluate((body) => ({
    below: body.scrollTop + body.clientHeight < body.scrollHeight - 1,
    above: body.scrollTop > 1,
    overflows: body.scrollHeight > body.clientHeight + 1,
  }));
  const below = page.getByTestId("first-run-wizard-scroll-cue-below");
  const above = page.getByTestId("first-run-wizard-scroll-cue-above");
  if (out.below) {
    await expect(below, `${where}: more below, so the cue below shows`).toBeVisible();
  } else {
    await expect(below, `${where}: nothing below, so no cue below`).toBeHidden();
  }
  if (out.above) {
    await expect(above, `${where}: scrolled, so the cue above shows`).toBeVisible();
  } else {
    await expect(above, `${where}: nothing above, so no cue above`).toBeHidden();
  }
  return out.overflows;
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
  test(`at ${viewport.width}×${viewport.height} the wizard card keeps one size, fits the screen, shows Looks good without scrolling and keeps Tab inside`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize(viewport);
    await page.goto(journey.workstation.baseURL);
    const boxes: CardBox[] = [];

    await expectStep(page, "welcome");
    boxes.push(await cardBox(page, "welcome"));
    await expectTabStaysInside(page, "welcome");

    await page.getByTestId("first-run-wizard-primary").click();
    await expectStep(page, "choose");
    boxes.push(await cardBox(page, "choose"));
    await expectTabStaysInside(page, "choose");

    await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
    await expectStep(page, "start_paper");
    boxes.push(await cardBox(page, "start_paper"));

    await page.getByTestId("first-run-wizard-primary").click();
    await expectStep(page, "status");
    await expect(page.getByTestId("first-run-wizard-sentence")).toHaveText(
      "Armed on paper, not checking automatically.",
    );
    await expect(
      page.getByTestId("first-run-wizard-assumption-fee-value"),
    ).not.toHaveText("Checking…");
    boxes.push(await cardBox(page, "status"));

    const looksGood = page.getByTestId("first-run-wizard-primary");
    await expect(looksGood).toHaveText("Looks good");
    await expect(looksGood).toBeEnabled();
    const scrolled = await page.evaluate(() => {
      const overlay = document.querySelector<HTMLElement>(
        '[data-testid="first-run-wizard"]',
      );
      return {
        window: window.scrollY,
        overlay: overlay?.scrollTop ?? -1,
      };
    });
    expect(scrolled, "nothing has scrolled on the status step").toEqual({
      window: 0,
      overlay: 0,
    });
    await expect(
      looksGood,
      "Looks good is wholly on screen without scrolling",
    ).toBeInViewport({ ratio: 1 });
    const hit = await looksGood.evaluate((button) => {
      const r = button.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return top !== null && button.contains(top);
    });
    expect(hit, "nothing covers Looks good").toBe(true);
    await expectTabStaysInside(page, "status");

    await looksGood.click();
    await expectStep(page, "win");
    boxes.push(await cardBox(page, "win"));
    await expectTabStaysInside(page, "win");

    const [first] = boxes;
    for (const box of boxes) {
      expect(
        Math.abs(box.width - first!.width),
        `card width on ${box.step} (${box.width}) matches welcome (${first!.width})`,
      ).toBeLessThanOrEqual(1);
      expect(
        Math.abs(box.height - first!.height),
        `card height on ${box.step} (${box.height}) matches welcome (${first!.height})`,
      ).toBeLessThanOrEqual(1);
      expect(box.x, `card on ${box.step} starts inside the viewport`).toBeGreaterThanOrEqual(0);
      expect(box.y, `card on ${box.step} starts inside the viewport`).toBeGreaterThanOrEqual(0);
      expect(
        box.x + box.width,
        `card on ${box.step} ends inside the viewport width`,
      ).toBeLessThanOrEqual(viewport.width);
      expect(
        box.y + box.height,
        `card on ${box.step} ends inside the viewport height`,
      ).toBeLessThanOrEqual(viewport.height);
    }
  });
}

test("the status step's honesty line is on screen without scrolling at 1440×900, 1280×800, 390×844 and 1366×640, and a scroll cue shows only while the step overflows", async ({
  journey,
}) => {
  const page = journey.page;
  await page.setViewportSize(STATUS_VIEWPORTS[0]);
  await page.goto(journey.workstation.baseURL);
  const overflowSeen = new Set<boolean>();

  await expectStep(page, "welcome");
  overflowSeen.add(await expectCueOnlyWhileOverflowing(page, "welcome at 1440×900"));
  await page.getByTestId("first-run-wizard-primary").click();
  await expectStep(page, "choose");
  await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
  await expectStep(page, "start_paper");
  await page.getByTestId("first-run-wizard-primary").click();
  await expectStep(page, "status");
  await expect(
    page.getByTestId("first-run-wizard-assumption-fee-value"),
  ).not.toHaveText("Checking…");

  const body = page.getByTestId("first-run-wizard-body");
  const honesty = page.getByTestId("first-run-wizard-assumptions-honesty");
  const cueBelow = page.getByTestId("first-run-wizard-scroll-cue-below");
  const cueAbove = page.getByTestId("first-run-wizard-scroll-cue-above");
  await expect(honesty).toHaveText("Paper results are not evidence of live returns.");

  for (const viewport of STATUS_VIEWPORTS) {
    const where = `status at ${viewport.width}×${viewport.height}`;
    await page.setViewportSize(viewport);
    const overflows = await expectCueOnlyWhileOverflowing(page, where);
    overflowSeen.add(overflows);

    const view = await page.evaluate(() => {
      const element = (id: string): HTMLElement =>
        document.querySelector<HTMLElement>(`[data-testid="${id}"]`)!;
      const scroller = element("first-run-wizard-body");
      const line = element("first-run-wizard-assumptions-honesty").getBoundingClientRect();
      const top = scroller.getBoundingClientRect().top + scroller.clientTop;
      return {
        windowScroll: window.scrollY,
        overlayScroll: element("first-run-wizard").scrollTop,
        bodyScroll: scroller.scrollTop,
        visibleTop: top,
        visibleBottom: top + scroller.clientHeight,
        lineTop: line.top,
        lineBottom: line.bottom,
        lineHeight: line.height,
      };
    });
    expect(
      { window: view.windowScroll, overlay: view.overlayScroll, body: view.bodyScroll },
      `${where}: nothing has scrolled`,
    ).toEqual({ window: 0, overlay: 0, body: 0 });
    expect(view.lineHeight, `${where}: the honesty line has a box`).toBeGreaterThan(0);

    // The line must be clear of the fade as well as inside the body.
    const clearBottom = (await cueBelow.isVisible())
      ? (await cueBelow.boundingBox())!.y
      : view.visibleBottom;
    expect(
      view.lineTop,
      `${where}: the honesty line starts inside the body's visible area`,
    ).toBeGreaterThanOrEqual(view.visibleTop);
    expect(
      view.lineBottom,
      `${where}: the honesty line ends above the fold and clear of the scroll cue`,
    ).toBeLessThanOrEqual(Math.min(view.visibleBottom, clearBottom));

    if (viewport.width === 1366) {
      expect(overflows, `${where}: the step overflows, so scrolling can be checked`).toBe(true);
      await body.evaluate((element) => {
        element.scrollTop = element.scrollHeight;
      });
      await expectCueOnlyWhileOverflowing(page, `${where}, scrolled to its end`);
      await expect(cueBelow).toBeHidden();
      await expect(cueAbove).toBeVisible();
      await body.evaluate((element) => {
        element.scrollTop = 0;
      });
      await expectCueOnlyWhileOverflowing(page, `${where}, scrolled back`);
      await expect(cueAbove).toBeHidden();
    }
  }

  // Opening Details makes the step longer; the cue follows the new size.
  await page.setViewportSize(STATUS_VIEWPORTS[0]);
  await page.getByText("Details", { exact: true }).click();
  overflowSeen.add(
    await expectCueOnlyWhileOverflowing(page, "status at 1440×900 with Details open"),
  );

  expect(
    [...overflowSeen].sort(),
    "the run saw a step that fits and one that overflows",
  ).toEqual([false, true]);
});
