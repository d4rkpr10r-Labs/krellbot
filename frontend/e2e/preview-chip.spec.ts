/**
 * The Preview chip (M46.A9, owner decision D8), at 1440×900 and 390×844,
 * against the real guarded workstation.
 *
 * - Research and Strategy studio show one "Preview" chip beside their page
 *   heading. Hover or keyboard focus opens its one-line tooltip, which stays
 *   inside the page; Escape closes it. On the phone the chip's tap target is
 *   at least 44 px tall and nothing scrolls sideways.
 * - Markets and Deploy show none. Markets' public feeds are route fakes, so
 *   nothing leaves this computer.
 * Contract: KRELL-SIGNAL-20261010.
 */
import type { Page } from "@playwright/test";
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

for (const viewport of VIEWPORTS) {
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
