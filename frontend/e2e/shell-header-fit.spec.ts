/**
 * The shell header fits (KRELL-SIGNAL-20261010).
 *
 * At laptop widths (1280px and up) the brand, every nav tab, More, the
 * status pill, Jobs, Ask Krell and Search share one row: More never wraps
 * onto a row of its own. With More open, its destinations take a second
 * row under the tabs, and nothing else moves below them.
 *
 * At 390px the tab strip scrolls sideways, and no tab is hidden from
 * keyboard or screen-reader users: each one is in the accessibility tree,
 * the arrow keys reach it, and focusing it brings all of it into view.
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

    // More open: its destinations take the row under the tabs; nothing else drops below them.
    await clickNav(page, "Research");
    const opened = await header(page);
    expect(opened.more.map((m) => m.label)).toEqual([...MORE]);
    expectSameRow(opened.tabs, `${width}px, More open`);
    const tabsBottom = Math.max(...opened.tabs.map((t) => t.bottom));
    const moreTop = Math.min(...opened.more.map((m) => m.top));
    expect(moreTop, `${width}px: More's destinations sit under the tabs`).toBeGreaterThanOrEqual(tabsBottom - 1);
    for (const other of opened.others) {
      expect(other.top, `${width}px, More open: ${other.label} stays above More's row`).toBeLessThan(moreTop);
    }
    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);
    journey.assertGuards();
  });
}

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
