/**
 * The shell header fits (KRELL-SIGNAL-20261010).
 *
 * At laptop widths (1280px and up) the brand, every nav tab, More, the
 * status pill, Jobs, Ask Krell and Search share one row: More never wraps
 * onto a row of its own. More is a dropdown menu (M41.3): opening it never
 * changes the header's height, Escape and a click outside close it, and a
 * More view's underline sits on the More toggle. Opened from the keyboard,
 * focus moves into the menu; Tab and Shift+Tab out of it close it where
 * focus lands, and Escape pressed in another control never pulls focus
 * back to More. The Jobs drawer opens full height, the wordmark sits on no
 * box, and the palette hint names this platform's key.
 *
 * At 390px the tab strip scrolls sideways, and no tab is hidden from
 * keyboard or screen-reader users: each one is in the accessibility tree,
 * the arrow keys reach it, and focusing it brings all of it into view. The
 * strip fades at an edge only while more tabs sit past it.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const PRIMARY = ["Krell", "Workspace", "Run", "Strategies", "Packs", "Settings"] as const;
const MORE = ["Research", "Markets", "Strategy studio", "Operations", "Deploy"] as const;

type Box = { label: string; top: number; bottom: number; centre: number };

/** Packs reads the catalogues through the engine; answer them here so nothing leaves loopback. */
async function stubPackNetwork(page: Page): Promise<void> {
  const fulfill = (body: unknown) => async (route: Route) => {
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

async function open(page: Page, baseURL: string, wait: () => Promise<void>, width: number, height: number): Promise<void> {
  await stubPackNetwork(page);
  await page.setViewportSize({ width, height });
  await page.goto(baseURL);
  await wait();
  // Measure the status pill as the engine reports it, not its placeholder.
  await expect(page.getByTestId("live-orders-status")).toHaveText("No live venues authorized");
}

/** Where each header control sits, once the bundled fonts are in. */
async function header(page: Page): Promise<{ height: number; tabs: Box[]; others: Box[]; more: Box[] }> {
  return page.evaluate(async () => {
    await document.fonts.ready;
    const box = (label: string, el: Element | null): Box => {
      if (!el) throw new Error(`${label} is not mounted`);
      const r = el.getBoundingClientRect();
      return { label, top: r.top, bottom: r.bottom, centre: r.top + r.height / 2 };
    };
    const nav = document.querySelector('[data-testid="kbot-nav"]');
    const all = (selector: string): Box[] =>
      Array.from(nav?.querySelectorAll(selector) ?? []).map((el) => box(el.textContent ?? "", el));
    return {
      height: document.querySelector(".kbot-shell__brandbar")!.getBoundingClientRect().height,
      tabs: all('[data-testid="kbot-nav-primary"] > button'),
      others: [
        box("brand", document.querySelector('[data-testid="kbot-shell-brand"]')),
        box("status", document.querySelector('[data-testid="kbot-status-strip"]')),
        box("jobs", document.querySelector(".kbot-jobs__trigger")),
        box("ask", document.querySelector('[data-testid="ask-krell"]')),
        box("search", document.querySelector('[data-testid="kbot-shell-palette-hint"]')),
      ],
      more: all('[data-testid="kbot-nav-more"]:not([hidden]) > button'),
    };
  });
}

function expectSameRow(boxes: Box[], where: string): void {
  const first = boxes[0]!;
  for (const box of boxes) {
    expect(
      Math.abs(box.centre - first.centre),
      `${where}: ${box.label} sits on the ${first.label} row (centre ${Math.round(box.centre)} vs ${Math.round(first.centre)})`,
    ).toBeLessThanOrEqual(6);
  }
}

async function sidewaysOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

for (const width of [1280, 1366, 1440]) {
  test(`at ${width}px the header keeps every control on one row`, async ({ journey }) => {
    const page = journey.page;
    await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), width, 800);

    const closed = await header(page);
    expect(closed.tabs.map((t) => t.label)).toEqual([...PRIMARY, "More"]);
    expectSameRow([...closed.tabs, ...closed.others], `${width}px, More closed`);
    expect(closed.height, `${width}px: the brand bar is one row tall`).toBeLessThanOrEqual(64);
    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);

    // More open: a menu under the tabs. The header keeps its height and
    // nothing in it moves.
    const nav = page.getByRole("navigation", { name: "Workstation navigation" });
    const toggle = nav.getByTestId("kbot-nav-more-toggle");
    const mainTop = await page.locator("main.kbot-shell__main").evaluate((el) => el.getBoundingClientRect().top);
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    const opened = await header(page);
    expect(opened.more.map((m) => m.label)).toEqual([...MORE]);
    expect(Math.abs(opened.height - closed.height), `${width}px: More open keeps the header's height`).toBeLessThanOrEqual(0.5);
    expectSameRow([...opened.tabs, ...opened.others], `${width}px, More open`);
    const tabsBottom = Math.max(...opened.tabs.map((t) => t.bottom));
    const moreTop = Math.min(...opened.more.map((m) => m.top));
    expect(moreTop, `${width}px: More's destinations sit under the tabs`).toBeGreaterThanOrEqual(tabsBottom - 1);
    expect(
      await page.locator("main.kbot-shell__main").evaluate((el) => el.getBoundingClientRect().top),
      `${width}px: More open does not push the page down`,
    ).toBeCloseTo(mainTop, 0);
    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);

    // Escape closes it and focus goes back to the toggle.
    await nav.getByRole("button", { name: "Research", exact: true }).focus();
    await page.keyboard.press("Escape");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toBeFocused();

    // A click outside closes it.
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await page.mouse.click(width / 2, 600);
    await expect(toggle).toHaveAttribute("aria-expanded", "false");

    // Picking a destination closes it, and the underline marks More.
    await clickNav(page, "Research");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toHaveAttribute("aria-current", "true");
    const after = await header(page);
    expect(Math.abs(after.height - closed.height), `${width}px: a More view keeps the header's height`).toBeLessThanOrEqual(0.5);
    await expect
      .poll(() =>
        page.evaluate(() => {
          const i = document.querySelector('[data-testid="kbot-nav-indicator"]')?.getBoundingClientRect();
          const t = document.querySelector('[data-testid="kbot-nav-more-toggle"]')!.getBoundingClientRect();
          return i ? Math.abs(i.left - t.left) + Math.abs(i.width - t.width) + Math.abs(i.bottom - t.bottom) : 99;
        }),
      )
      .toBeLessThan(2);
    journey.assertGuards();
  });
}

test("More opened from the keyboard takes focus, closes when focus leaves, and Escape elsewhere keeps focus", async ({
  journey,
}) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), 1440, 900);
  const nav = page.getByRole("navigation", { name: "Workstation navigation" });
  const toggle = nav.getByTestId("kbot-nav-more-toggle");
  const research = nav.getByRole("button", { name: "Research", exact: true });
  const current = nav.locator('[aria-current="page"]');
  await expect(current).toHaveCount(1);

  // Enter on More opens it with focus on its first destination.
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(research).toBeFocused();

  // Tab out of the menu closes it. Focus stays where Tab put it, and a
  // later Escape leaves it there.
  await page.keyboard.press("Tab");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  const landed = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el || el === document.body || document.querySelector('[data-testid="kbot-nav"]')?.contains(el)) {
      return false;
    }
    el.dataset.e2eTabLanded = "1";
    return true;
  });
  expect(landed, "Tab from the menu lands on a control outside the nav").toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-e2e-tab-landed="1"]')).toBeFocused();
  await expect(toggle).not.toBeFocused();

  // Shift+Tab out of the menu closes it too, on the strip's current tab.
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(research).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(current).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(current).toBeFocused();

  // Escape inside the menu still closes it and returns focus to More.
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(research).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toBeFocused();

  // Open, then focus another control without leaving through More (the
  // click's focus dropped first): Escape there shuts the menu and leaves
  // focus on that control.
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  const ask = page.getByTestId("ask-krell");
  await ask.focus();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(ask).toBeFocused();
  journey.assertGuards();
});

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`at ${width}px the Jobs drawer opens full height and the wordmark sits on no box`, async ({ journey }) => {
    const page = journey.page;
    await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), width, height);

    const brand = await page.getByTestId("kbot-shell-brand").evaluate((el) => {
      const style = getComputedStyle(el);
      return { border: style.borderTopWidth, background: style.backgroundColor };
    });
    expect(brand.border).toBe("0px");
    expect(brand.background).toBe("rgba(0, 0, 0, 0)");

    const trigger = page.getByRole("button", { name: "Jobs", exact: true });
    await trigger.click();
    const dialog = page.getByTestId("kbot-jobs-dialog");
    await expect(dialog).toBeVisible();
    const boxes = await page.evaluate(() => {
      const scrim = document.querySelector("#kbot-jobs-drawer")!.getBoundingClientRect();
      const panel = document.querySelector('[data-testid="kbot-jobs-dialog"]')!.getBoundingClientRect();
      const inHeader = Boolean(document.querySelector(".kbot-shell__header #kbot-jobs-drawer"));
      return { scrimHeight: scrim.height, scrimTop: scrim.top, panelHeight: panel.height, inHeader };
    });
    expect(boxes.inHeader).toBe(false);
    expect(boxes.scrimTop).toBe(0);
    expect(boxes.scrimHeight).toBe(height);
    expect(boxes.panelHeight, `${width}px: the drawer is more than a sliver`).toBeGreaterThan(120);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
    journey.assertGuards();
  });
}

test("the palette hint names the key this platform uses", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), 1600, 900);
  const platform = await page.evaluate(() => navigator.platform);
  const keys = page.getByTestId("kbot-shell-palette-hint").locator(".kbot-shell__palette-keys");
  await expect(keys).toHaveText(/mac|iphone|ipad/i.test(platform) ? "⌘K" : "Ctrl K");
  journey.assertGuards();
});

test("at 390px every nav tab stays reachable by keyboard and screen reader", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), 390, 844);

  expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);
  const nav = page.getByRole("navigation", { name: "Workstation navigation" });
  // getByRole only finds controls exposed to assistive technology.
  for (const label of [...PRIMARY, "More"]) {
    await expect(nav.getByRole("button", { name: label, exact: true })).toHaveCount(1);
  }

  // Roving focus: Home goes to the first tab, then the arrows walk the strip.
  await nav.getByRole("button", { name: "Workspace", exact: true }).focus();
  await page.keyboard.press("Home");
  for (const [index, label] of [...PRIMARY, "More", MORE[0]].entries()) {
    if (index > 0) {
      await page.keyboard.press("ArrowRight");
    }
    const focused = nav.getByRole("button", { name: label, exact: true });
    await expect(focused).toBeFocused();
    await expect
      .poll(
        async () => {
          const box = await focused.boundingBox();
          return box !== null && box.x >= 0 && box.x + box.width <= 390 + 0.5;
        },
        { message: `${label} is wholly in view once focused` },
      )
      .toBe(true);
  }
  await expect(nav.getByTestId("kbot-nav-more-toggle")).toHaveAttribute("aria-expanded", "true");
  expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);
  journey.assertGuards();
});

test("at 390px the strip fades only at an edge with more tabs past it", async ({ journey }) => {
  const page = journey.page;
  await open(page, journey.workstation.baseURL, () => journey.waitForSessionReady(page), 390, 844);
  const strip = page.getByTestId("kbot-nav-primary");
  // Six tabs and More do not fit in 390px, so the strip scrolls.
  expect(await strip.evaluate((el) => el.scrollWidth > el.clientWidth + 1)).toBe(true);
  await strip.evaluate((el) => {
    el.scrollLeft = 0;
  });
  await expect(strip).toHaveAttribute("data-fade", "end");
  const fadeAtStart = await strip.evaluate((el) => getComputedStyle(el).maskImage);
  expect(fadeAtStart).toContain("linear-gradient");
  await strip.evaluate((el) => {
    el.scrollLeft = el.scrollWidth;
  });
  await expect(strip).toHaveAttribute("data-fade", "start");
  journey.assertGuards();
});

test("at 390px the current tab shows in full when a link opens it", async ({ journey }) => {
  const page = journey.page;
  await stubPackNetwork(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${journey.workstation.baseURL.replace(/\/$/, "")}/?view=settings`);
  await journey.waitForSessionReady(page);

  const nav = page.getByRole("navigation", { name: "Workstation navigation" });
  const current = nav.getByRole("button", { name: "Settings", exact: true });
  await expect(current).toHaveAttribute("aria-current", "page");
  await expect
    .poll(async () => {
      const box = await current.boundingBox();
      return box !== null && box.x >= 0 && box.x + box.width <= 390 + 0.5;
    })
    .toBe(true);
  journey.assertGuards();
});
