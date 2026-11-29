/**
 * Shell motion (docs/design-system.md, "Motion"; tokens in
 * frontend/src/styles/tokens.css, timed to krellbot.dev).
 *
 * Pins, on a real guarded workstation:
 *
 * 1. Buttons and nav tabs carry non-zero transition durations that come
 *    from the motion tokens, and the pressed state scales the button down.
 * 2. The active-tab underline is a single element that moves (by
 *    transform) when another tab is selected.
 * 3. A view change fades the new view in (opacity animation, at or under
 *    200ms).
 * 4. Under `prefers-reduced-motion: reduce` every one of those computes a
 *    zero transition and animation duration and no press transform.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

type Timing = { transition: number[]; animation: number[]; animationName: string };

/** Longest durations in a computed `a, b` list, in milliseconds. */
function seconds(list: string): number[] {
  return list.split(",").map((part) => {
    const v = part.trim();
    return v.endsWith("ms") ? parseFloat(v) : parseFloat(v) * 1000;
  });
}

async function timing(page: Page, selector: string): Promise<Timing> {
  return page.locator(selector).first().evaluate((el) => {
    const s = getComputedStyle(el);
    return {
      transitionDuration: s.transitionDuration,
      animationDuration: s.animationDuration,
      animationName: s.animationName,
    };
  }).then((raw) => ({
    transition: seconds(raw.transitionDuration),
    animation: seconds(raw.animationDuration),
    animationName: raw.animationName,
  }));
}

async function token(page: Page, name: string): Promise<number> {
  const value = await page.evaluate(
    (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim(),
    name,
  );
  return seconds(value)[0];
}

async function indicatorTransform(page: Page): Promise<string> {
  return page.getByTestId("kbot-nav-indicator").evaluate((el) => getComputedStyle(el).transform);
}

/**
 * The Packs view loads the signed catalogue and the community index on
 * mount, and the engine would fetch krellbot.dev and raw.githubusercontent
 * for them (the journey network guard refuses that). Fake both, loopback-only,
 * the way packs-browse-install.spec.ts does.
 */
async function stubPackNetwork(page: Page): Promise<void> {
  const fulfill = (body: unknown) => async (route: import("@playwright/test").Route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  };
  await page.route(
    "**/api/v1/catalogue",
    fulfill({ schema_version: "1", catalogue_version: "1", updated: "2026-11-16T00:00:00Z", packs: [] }),
  );
  await page.route(
    "**/api/v1/community/index",
    fulfill({ schema_version: "1", index_url: "https://raw.githubusercontent.com/", packs: [] }),
  );
}

async function open(page: Page, baseURL: string, wait: () => Promise<void>): Promise<void> {
  await stubPackNetwork(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(baseURL);
  await wait();
  await expect(page.getByTestId("kbot-nav-indicator")).toBeAttached();
}

const NAV_TAB = '[data-testid="kbot-nav-primary"] .kbot-nav__item';
const PLAIN_BUTTON = ".kbot-shell__palette-hint";

test("buttons, tabs, the underline and the view fade take their durations from the motion tokens", async ({
  journey,
}) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page));

  const lift = await token(page, "--motion-duration-site-lift");
  const color = await token(page, "--motion-duration-site-color");
  const press = await token(page, "--motion-duration-press");
  const tab = await token(page, "--motion-duration-tab");
  const view = await token(page, "--motion-duration-view");
  expect(view).toBeGreaterThan(0);
  expect(view).toBeLessThanOrEqual(200);

  for (const selector of [NAV_TAB, PLAIN_BUTTON]) {
    const t = await timing(page, selector);
    expect(t.transition.length, selector).toBeGreaterThan(0);
    for (const ms of t.transition) expect(ms, selector).toBeGreaterThan(0);
    expect(t.transition, selector).toEqual(expect.arrayContaining([lift, color]));
  }
  const indicator = await timing(page, '[data-testid="kbot-nav-indicator"]');
  expect(indicator.transition).toEqual([tab]);

  // Pressed state: scaled down, on the quick press duration.
  const button = page.locator(PLAIN_BUTTON).first();
  const box = (await button.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await expect
    .poll(() => button.evaluate((el) => getComputedStyle(el).transform), { timeout: 2_000 })
    .not.toBe("none");
  const pressed = await timing(page, PLAIN_BUTTON);
  expect(pressed.transition).toEqual(Array(pressed.transition.length).fill(press));
  await page.mouse.up();
});

test("the active-tab underline slides to the tab that was selected", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page));
  await clickNav(page, "Strategies");
  await page.waitForTimeout(400);
  const before = await indicatorTransform(page);
  const beforeCount = await page.getByTestId("kbot-nav-indicator").count();

  await clickNav(page, "Packs");
  // It leaves the old tab by transform: a different matrix right away or
  // mid-flight, never a jump of the element or a second underline.
  await expect.poll(() => indicatorTransform(page), { timeout: 2_000 }).not.toBe(before);
  await page.waitForTimeout(400);
  const after = await indicatorTransform(page);
  expect(after).not.toBe(before);
  expect(await page.getByTestId("kbot-nav-indicator").count()).toBe(beforeCount);

  // At rest it sits under the active tab.
  const placed = await page.evaluate(() => {
    const i = document.querySelector('[data-testid="kbot-nav-indicator"]')!.getBoundingClientRect();
    const t = document.querySelector(".kbot-nav__item--active")!.getBoundingClientRect();
    return { dx: Math.abs(i.left - t.left), dw: Math.abs(i.width - t.width), dy: Math.abs(i.bottom - t.bottom) };
  });
  expect(placed.dx).toBeLessThan(1);
  expect(placed.dw).toBeLessThan(1);
  expect(placed.dy).toBeLessThan(1);
});

test("changing view fades the new view in", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page));
  await clickNav(page, "Strategies");
  await page.waitForTimeout(400);
  const view = await token(page, "--motion-duration-view");

  // Mark the current view root, then switch: the old root unmounts and the
  // new one is a fresh element that receives the fade as it mounts.
  await page.evaluate(() => {
    const root = document.querySelector("main.kbot-shell__main > *");
    root?.setAttribute("data-before-switch", "1");
    (window as unknown as { __fades: number }).__fades = 0;
    document.querySelector("main.kbot-shell__main")!.addEventListener("animationstart", (event) => {
      if ((event as AnimationEvent).animationName === "kbot-shell-view-fade") {
        (window as unknown as { __fades: number }).__fades += 1;
      }
    });
  });
  await clickNav(page, "Packs");
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __fades: number }).__fades))
    .toBeGreaterThan(0);
  expect(await page.locator("main.kbot-shell__main [data-before-switch]").count()).toBe(0);
  const t = await timing(page, "main.kbot-shell__main > *");
  expect(t.animationName).toBe("kbot-shell-view-fade");
  expect(t.animation[0]).toBe(view);
  expect(t.animation[0]).toBeLessThanOrEqual(200);
});

test("pressing a filled primary button keeps its fill", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page));
  // Filled primaries (Save, Start) live on these views; check each one shown.
  let checked = 0;
  for (const view of ["Strategies", "Run", "Research"]) {
    await clickNav(page, view);
    await page.waitForTimeout(500);
    const primaries = page.locator(
      "main.kbot-shell__main button[class*='--primary']:visible:not(:disabled)",
    );
    for (let i = 0; i < (await primaries.count()); i++) {
      const primary = primaries.nth(i);
      const fill = () => primary.evaluate((el) => getComputedStyle(el).backgroundColor);
      expect(await fill()).not.toBe("rgba(0, 0, 0, 0)");
      await primary.scrollIntoViewIfNeeded();
      const box = (await primary.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      // Let the hover transition settle: the hovered fill is the baseline.
      await page.waitForTimeout(500);
      const hovered = await fill();
      await page.mouse.down();
      await page.waitForTimeout(300);
      expect(await primary.evaluate((el) => el.matches(":active")), `${view} primary ${i} is pressed`).toBe(true);
      // The press dims by filter; it must not swap the fill for another colour.
      expect(await fill(), `${view} primary ${i} keeps its fill while pressed`).toBe(hovered);
      // Release off the button so the press never triggers its action.
      await page.mouse.move(2, 2);
      await page.mouse.up();
      checked += 1;
    }
  }
  expect(checked).toBeGreaterThan(0);
});

test("reduced motion turns every shell transition and animation off", async ({ journey }) => {
  const page = journey.page;
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page));
  await clickNav(page, "Strategies");
  await clickNav(page, "Packs");

  for (const selector of [NAV_TAB, PLAIN_BUTTON, '[data-testid="kbot-nav-indicator"]', "main.kbot-shell__main > *"]) {
    const t = await timing(page, selector);
    for (const ms of [...t.transition, ...t.animation]) expect(ms, selector).toBe(0);
    expect(t.animationName, selector).toBe("none");
  }

  // No press scale either.
  const button = page.locator(PLAIN_BUTTON).first();
  const box = (await button.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  expect(await button.evaluate((el) => getComputedStyle(el).transform)).toBe("none");
  await page.mouse.up();
});
