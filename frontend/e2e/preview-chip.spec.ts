/**
 * The Preview chip (M46.A9, owner decision D8), at 1440×900 and 390×844,
 * against the real guarded workstation.
 *
 * - Research and Strategy studio show one "Preview" chip beside their page
 *   heading. Hover or keyboard focus opens its one-line tooltip, which stays
 *   inside the page; Escape closes it. On the phone the chip's tap target is
 *   at least 44 px tall and nothing scrolls sideways.
 * - The tooltip is hoverable (WCAG 2.2 SC 1.4.13): a pointer moving slowly
 *   from the chip onto the tooltip never closes it on the way, and it stays
 *   open there until Escape or the pointer leaves the chip and tooltip.
 * - Markets and Deploy show none. Markets' public feeds are route fakes, so
 *   nothing leaves this computer.
 * Contract: KRELL-SIGNAL-20261010.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

const TIPS = {
  Research: "Research's screens and backtest options may change in a later release.",
  "Strategy studio": "Strategy studio's graph editor may change in a later release.",
} as const;

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

/** Counts every time the tooltip is hidden from now on. */
async function watchTipHides(page: Page): Promise<void> {
  await page.evaluate(() => {
    const tip = document.querySelector('[data-testid="preview-chip-tip"]');
    const win = window as unknown as { __tipHides: number };
    win.__tipHides = 0;
    new MutationObserver(() => {
      if (tip?.hasAttribute("hidden")) win.__tipHides += 1;
    }).observe(tip!, { attributes: true, attributeFilter: ["hidden"] });
  });
}

async function tipHides(page: Page): Promise<number> {
  // Two frames, so any pending close has rendered before we count.
  await page.evaluate(
    () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
  );
  return page.evaluate(() => (window as unknown as { __tipHides: number }).__tipHides);
}

/** Moves the pointer straight down, one pixel at a time, from the chip onto the tooltip. */
async function crossToTip(page: Page, label: Locator, tip: Locator): Promise<void> {
  const labelBox = (await label.boundingBox())!;
  const tipBox = (await tip.boundingBox())!;
  const x = Math.round(labelBox.x + labelBox.width / 2);
  expect(x).toBeGreaterThan(tipBox.x);
  expect(x).toBeLessThan(tipBox.x + tipBox.width);
  const from = Math.round(labelBox.y + labelBox.height / 2);
  const to = Math.round(tipBox.y + tipBox.height / 2);
  expect(to).toBeGreaterThan(from);
  for (let y = from; y <= to; y += 1) {
    await page.mouse.move(x, y);
  }
}

for (const viewport of VIEWPORTS) {
  test(`The Preview tooltip stays open on the way to it and closes on Escape or leaving at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    for (const view of Object.keys(TIPS)) {
      await clickNav(page, view);
      await expect(page.getByRole("heading", { level: 1, name: view, exact: true })).toBeVisible();
      await page.mouse.move(0, viewport.height - 1);
      const chip = page.getByTestId("preview-chip");
      const label = chip.getByRole("button", { name: "Preview" });
      const tip = chip.getByTestId("preview-chip-tip");

      // Slowly from the chip onto the tooltip: it never closes, and stays open there.
      await label.hover();
      await expect(tip).toBeVisible();
      await expect(label).not.toBeFocused();
      await watchTipHides(page);
      await crossToTip(page, label, tip);
      expect(await tipHides(page), `${view}: the tooltip closed on the way to it`).toBe(0);
      await expect(tip).toBeVisible();

      // Escape closes it while the pointer rests on it, with focus elsewhere.
      await page.keyboard.press("Escape");
      await expect(tip).toBeHidden();

      // Leaving the chip and the tooltip closes it.
      await page.mouse.move(0, viewport.height - 1);
      await label.hover();
      await expect(tip).toBeVisible();
      await crossToTip(page, label, tip);
      await expect(tip).toBeVisible();
      await page.mouse.move(0, viewport.height - 1);
      await expect(tip).toBeHidden();
    }
  });

  test(`Research and Strategy studio show one Preview chip with its tooltip at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    for (const [view, words] of Object.entries(TIPS)) {
      await clickNav(page, view);
      const title = page.getByRole("heading", { level: 1, name: view, exact: true });
      await expect(title).toBeVisible();
      const chips = page.getByTestId("preview-chip");
      await expect(chips).toHaveCount(1);
      const chip = chips.first();
      await expect(chip).toBeVisible();
      const label = chip.getByRole("button", { name: "Preview" });
      await expect(label).toHaveAccessibleDescription(words);

      // Beside the heading, on its row.
      const titleBox = (await title.boundingBox())!;
      const chipBox = (await chip.boundingBox())!;
      expect(chipBox.y).toBeLessThan(titleBox.y + titleBox.height + 8);

      const tip = chip.getByTestId("preview-chip-tip");
      // clickNav leaves the pointer on the menu item it picked; park it clear of the chip.
      await page.mouse.move(0, viewport.height - 1);
      await expect(tip).toBeHidden();
      await label.hover();
      await expect(tip).toBeVisible();
      await expect(tip).toHaveText(words);
      const tipBox = (await tip.boundingBox())!;
      expect(tipBox.x).toBeGreaterThanOrEqual(0);
      expect(tipBox.x + tipBox.width).toBeLessThanOrEqual(viewport.width);
      if (viewport.width > 640) {
        // One line on a wide screen.
        expect(tipBox.height).toBeLessThan(40);
      }
      await expectNoSidewaysScroll(page);

      await page.mouse.move(0, viewport.height - 1);
      await expect(tip).toBeHidden();
      await label.focus();
      await expect(tip).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(tip).toBeHidden();

      if (viewport.width <= 640) {
        const target = (await label.boundingBox())!;
        expect(target.height).toBeGreaterThanOrEqual(44);
      }
      await expectNoSidewaysScroll(page);
    }
  });

  test(`Markets and Deploy show no Preview chip at ${viewport.name}`, async ({ journey }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.route(
      (url) => url.pathname.startsWith("/api/v1/markets/prediction"),
      (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }),
    );
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    for (const view of ["Markets", "Deploy"]) {
      await clickNav(page, view);
      await expect(page.getByRole("heading", { level: 1, name: view, exact: true })).toBeVisible();
      await expect(page.getByTestId("preview-chip")).toHaveCount(0);
      await expectNoSidewaysScroll(page);
    }
  });
}
