/**
 * A starter's example run in Workspace's starter chooser and the first-run
 * wizard (docs/offline-examples.md, docs/design-system.md,
 * KRELL-SIGNAL-20261010; ADR 1108).
 *
 * At 390×844 and 1440×900, opening a starter's example loads its saved
 * simulations without an API call, moves focus to its heading and keeps
 * every control at least 44px tall with no sideways scroll. In the
 * chooser the browser matches the served pack to the one the run used
 * before it shows a number. In the wizard the example opens under the
 * tiles and keeps its own market whichever exchange is picked. Reset
 * leaves focus on the buy size, and closing returns focus to the link.
 * Every wait is an auto-waiting assertion; no step sleeps on time.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";

const VIEWPORTS = [
  { name: "390×844", width: 390, height: 844 },
  { name: "1440×900", width: 1440, height: 900 },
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

async function expectNoSidewaysScroll(page: Page, scroller?: Locator): Promise<void> {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
    .toBeLessThanOrEqual(1);
  if (scroller) {
    expect(await scroller.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(1);
  }
}

/** Opens a closed example from its link, checks it and closes it again from the link. */
async function exploreAndClose(page: Page, toggle: Locator, title: string, scroller?: Locator): Promise<Locator> {
  await expect(toggle).toHaveText("See an example run");
  await toggle.click();
  // The label says the state, once: no aria-expanded repeats it.
  await expect(toggle).toHaveText("Close example run");
  await expect(toggle).not.toHaveAttribute("aria-expanded");
  const example = page.getByRole("region", { name: `${title}: what buy size changes` });
  await expect(example.getByRole("heading", { name: `${title}: what buy size changes` })).toBeFocused();
  await expect(example).toContainText(
    "84 hourly candles for SUI/USD on Kraken, made up so that each starter makes one gain and one loss.",
  );
  await expect(example).toContainText("the totals do not show which starter is better.");
  await expect(example).toContainText("A stop price is never a guaranteed fill.");

  const size = example.getByLabel("Buy size");
  const reset = example.getByRole("button", { name: "Reset buy size" });
  await expect(example.getByRole("status")).toHaveText(/^20%: the gain was .+ USD and the loss .+ USD, after fees\./);
  await size.selectOption("5");
  await expect(example.getByRole("status")).toHaveText(/^5%: the gain was /);
  await expectTallControls([size, reset, toggle]);
  await expectNoSidewaysScroll(page, scroller);

  await reset.click();
  await expect(size).toHaveValue("20");
  await expect(size).toBeFocused();

  await toggle.click();
  await expect(example).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveText("See an example run");
  return example;
}

for (const viewport of VIEWPORTS) {
  test(`at ${viewport.name} a chooser card's example run opens inside its card, resets and closes from stored answers alone`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await page.getByTestId("app-home-cta-paper").click();
    // A card is its list row: the starter with its one button, Use, then the example link and example.
    const item = page.getByTestId("starter-picker-item-starter-range-breakout");
    const card = page.locator("li.kbot-starter-picker__row", { has: item });
    await expect(card).toBeVisible();
    await expect(item.getByRole("button")).toHaveCount(1);
    const calls = watchCalls(page);

    // Its name follows its state ("See …" or "Close example run of Range breakout").
    const toggle = card.getByRole("button", { name: /^(See an|Close) example run of Range breakout$/ });
    await toggle.click();
    const example = card.getByRole("region", { name: "Range breakout: what buy size changes" });
    // The served pack is the one the run used, so its numbers show, inside the card and within it.
    await expect(example.getByRole("status")).toHaveText(
      "20%: the gain was 30.47 USD and the loss 11.87 USD, after fees. The run ends with 1,018.60 USD and no SUI.",
    );
    const [box, inside] = [await card.boundingBox(), await example.boundingBox()];
    expect(inside!.x).toBeGreaterThanOrEqual(box!.x);
    expect(inside!.x + inside!.width).toBeLessThanOrEqual(box!.x + box!.width + 1);
    await toggle.click();
    await expect(toggle).toBeFocused();

    await exploreAndClose(page, toggle, "Range breakout");
    expect(calls).toEqual([]);
  });
}

test.describe("on the first-run wizard's choose step", () => {
  test.use({ wizardColdOpen: "fresh" });

  for (const viewport of VIEWPORTS) {
    test(`at ${viewport.name} a starter's example run opens under the tiles with its own market, and Try still works`, async ({
      journey,
    }) => {
      const { page, workstation } = journey;
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(workstation.baseURL);
      const wizard = page.getByTestId("first-run-wizard");
      await page.getByTestId("first-run-wizard-primary").click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "choose");
      await page.getByTestId("first-run-wizard-market").selectOption("coinbase");
      const calls = watchCalls(page);

      const tile = page.getByTestId("first-run-wizard-tile-starter-mean-reversion-band");
      const toggle = tile.getByRole("button", { name: /^(See an|Close) example run of Mean reversion$/ });
      await toggle.click();
      const example = page.getByRole("region", { name: "Mean reversion: what buy size changes" });
      await expect(example).toContainText("whatever market you choose for your run");
      const body = page.getByTestId("first-run-wizard-body");
      const [frame, open, cell] = [await body.boundingBox(), await example.boundingBox(), await tile.boundingBox()];
      expect(open!.x).toBeGreaterThanOrEqual(frame!.x);
      expect(open!.x + open!.width).toBeLessThanOrEqual(frame!.x + frame!.width + 1);
      // Under the tiles, not inside one: on a wide screen it spans wider than a tile.
      expect(open!.y).toBeGreaterThanOrEqual(cell!.y + cell!.height);
      if (viewport.width >= 720) expect(open!.width).toBeGreaterThan(cell!.width + 1);
      await toggle.click();
      await expect(toggle).toBeFocused();

      await exploreAndClose(page, toggle, "Mean reversion", body);
      await expect(page.getByTestId("first-run-wizard-market")).toHaveValue("coinbase");
      expect(calls).toEqual([]);

      await page.getByTestId("first-run-wizard-use-starter-mean-reversion-band").click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "start_paper");
      await expect(page.getByTestId("first-run-wizard-market-summary")).toContainText("BTC/USD");
    });
  }
});
