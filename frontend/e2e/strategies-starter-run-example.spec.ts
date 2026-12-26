/**
 * A starter's example run in Strategies, under Free Starter Examples
 * (docs/offline-examples.md, docs/design-system.md, KRELL-SIGNAL-20261010;
 * ADR 1108).
 *
 * At 1440×900, 390×844 and 320×640, the first chooser (no draft) and the
 * compact one above a draft both open a starter's saved run inside its
 * row, with no API call. Focus moves to the example's heading; Tab reaches
 * its buy size and Shift+Tab its link. Reset leaves focus on the buy size
 * and closing returns it to the link. Every control is at least 44px tall
 * and the page never scrolls sideways. Opening, changing and closing an
 * example above a draft leaves its text and caret as they were. Every wait
 * is an auto-waiting assertion; no step sleeps on time.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
  { name: "320×640", width: 320, height: 640 },
] as const;

/** Background reads may poll; an example adds no simulation, no catalogue read and no write. */
function watchCalls(page: Page): string[] {
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/") && (request.method() !== "GET" || /backtest|stop-variant|packs\/starters/.test(path))) {
      calls.push(`${request.method()} ${path}`);
    }
  });
  return calls;
}

async function expectTallControls(controls: Locator[]): Promise<void> {
  for (const control of controls) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
    .toBeLessThanOrEqual(1);
}

/** A starter's list row: the starter with its one button, Use, then the example link and example. */
function starterRow(page: Page, id: string): { item: Locator; row: Locator } {
  const item = page.getByTestId(`starter-picker-item-${id}`);
  return { item, row: page.locator("li.kbot-starter-picker__row", { has: item }) };
}

/** Opens a closed example from its link inside its row, changes and resets its buy size, and closes it. */
async function exploreAndClose(page: Page, id: string, title: string): Promise<void> {
  const { item, row } = starterRow(page, id);
  await expect(item.getByRole("button")).toHaveCount(1);
  // The link's name follows its state: "See an example run of …", then "Close example run of …".
  const toggle = row.getByRole("button", { name: new RegExp(`example run of ${title}$`) });
  await expect(toggle).toHaveText("See an example run");
  await toggle.click();
  await expect(toggle).toHaveText("Close example run");
  const example = row.getByRole("region", { name: `${title}: what buy size changes` });
  await expect(example.getByRole("heading", { level: 3, name: `${title}: what buy size changes` })).toBeFocused();
  // The served pack is the one the run used, so its numbers show, inside the row and within it.
  await expect(example.getByRole("status")).toHaveText(/^\d+%: the gain was .+ USD and the loss .+ USD, after fees\./);
  const [box, inside] = [await row.boundingBox(), await example.boundingBox()];
  expect(inside!.x).toBeGreaterThanOrEqual(box!.x);
  expect(inside!.x + inside!.width).toBeLessThanOrEqual(box!.x + box!.width + 1);

  const size = example.getByLabel("Buy size");
  const reset = example.getByRole("button", { name: "Reset buy size" });
  // Keyboard order: the link, then the example's controls.
  await page.keyboard.press("Tab");
  await expect(size).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(toggle).toBeFocused();
  const original = await size.inputValue();
  await size.selectOption("5");
  await expect(example.getByRole("status")).toHaveText(/^5%: the gain was /);
  await expectTallControls([size, reset, toggle, item.getByRole("button")]);
  await expectNoSidewaysScroll(page);
  await reset.click();
  await expect(size).toHaveValue(original);
  await expect(size).toBeFocused();

  await toggle.click();
  await expect(example).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveText("See an example run");
}

for (const viewport of VIEWPORTS) {
  test(`at ${viewport.name} Strategies opens a starter's example run in both choosers and leaves the draft as it was`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    const picker = page.getByTestId("starter-picker");
    await picker.scrollIntoViewIfNeeded();
    const breakout = starterRow(page, "starter-range-breakout");
    await expect(breakout.item).toBeVisible({ timeout: 20_000 });
    await expect(picker).not.toHaveAttribute("data-compact");
    const calls = watchCalls(page);

    // The first chooser: no draft yet.
    await exploreAndClose(page, "starter-range-breakout", "Range breakout");

    // Use starts a draft; the compact chooser sits above it. Put the caret in its rules.
    await breakout.item.getByRole("button", { name: "Use Range breakout" }).click();
    await expect(page.getByText("No saved revision yet — Save creates one.")).toBeVisible();
    await expect(picker).toHaveAttribute("data-compact", "true");
    const raw = await openTechnicalJson(page);
    const text = await raw.inputValue();
    await raw.focus();
    await raw.evaluate((field: HTMLTextAreaElement) => field.setSelectionRange(5, 9));
    await picker.scrollIntoViewIfNeeded();

    await exploreAndClose(page, "starter-mean-reversion-band", "Mean reversion");

    // The same draft, text and caret: nothing saved, checked or requested.
    await expect(raw).toHaveValue(text);
    expect(await raw.evaluate((field: HTMLTextAreaElement) => [field.selectionStart, field.selectionEnd])).toEqual([5, 9]);
    await expect(page.getByText("No saved revision yet — Save creates one.")).toBeVisible();
    await expect(page.getByTestId("editor-save-status")).toHaveText("");
    expect(calls).toEqual([]);
  });
}
