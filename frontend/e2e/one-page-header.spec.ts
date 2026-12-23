/**
 * One page anatomy (docs/design-system.md, "Amendment 2026-11-30": Type,
 * Gradient text and Width; contract KRELL-SIGNAL-20261010).
 *
 * At 1440×900 and 390×844, every view opens with the same page header:
 *
 * 1. One h1. The view has exactly one visible h1, and it is the first
 *    heading in the main content.
 * 2. No panel. The header that holds it paints no fill, border or radius.
 * 3. One title size. The title is `--font-size-2xl` (40px) on the
 *    desktop and `--font-size-xl` (28px) on the phone, in `--text`. Only
 *    Home's title is gradient text.
 * 4. One column. On the desktop the calm views (Home, Run, Strategies,
 *    Packs, Settings, Krell) share one centred column no wider than
 *    `--page-column-max`; the power views (Research, Studio, Operations,
 *    Deploy) use the full width.
 * 5. One visible subtitle. Each view's subtitle shows at both widths, with
 *    its paper-only, simulated or live-off statement where it has one, and
 *    Operations keeps its read-age line under it.
 *
 * It also pins the Strategies editor's steps: numbered 1, 2, 3, in the
 * page's order and in the order they read on screen.
 *
 * Fresh guarded workstation per test, wizard dismissed. Packs' catalogue and
 * Markets' prediction feeds are route fakes, so nothing leaves this computer.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900, phone: false },
  { name: "390×844", width: 390, height: 844, phone: true },
] as const;

/** `--font-size-2xl` on the desktop, `--font-size-xl` on the phone. */
const TITLE_PX = { desktop: 40, phone: 28 } as const;
/** `--page-column-max` (docs/design-system.md, Width). */
const PAGE_COLUMN_MAX_PX = 1080;

type Width = "calm" | "power" | "own";

/**
 * Every view, the nav label that opens it, its title, its width, and words
 * its subtitle shows: the paper-only, simulated or live-off statement where
 * the view's header carries one (owner decision 5: none may be hidden).
 */
const VIEWS: ReadonlyArray<{ nav: string; title: string; width: Width; says: string; mode?: string }> = [
  {
    nav: "Workspace",
    title: "Paper trading on this computer",
    width: "calm",
    says: "Live trading stays off in this release.",
  },
  // Every Guided subtitle names the pretend money.
  { nav: "Run", title: "Run", width: "calm", mode: "Guided", says: "pretend money" },
  { nav: "Run", title: "Run", width: "calm", mode: "Advanced", says: "Review simulated fills and balances." },
  {
    nav: "Strategies",
    title: "Strategies",
    width: "calm",
    says: "Start with a crypto strategy or reopen a saved version from your library.",
  },
  {
    nav: "Packs",
    title: "Packs",
    width: "calm",
    says: "Add ready-made strategies to your library from the signed catalogue or the community index.",
  },
  { nav: "Settings", title: "Settings", width: "calm", says: "Trading is paper-only." },
  { nav: "Krell", title: "Krell", width: "calm", says: "AI is optional." },
  {
    nav: "Research",
    title: "Research",
    width: "power",
    says: "Simulations and fixtures are not market performance or live trading results.",
  },
  {
    nav: "Strategy studio",
    title: "Strategy studio",
    width: "power",
    says: "Inspect how indicators connect to entry and exit rules.",
  },
  {
    nav: "Operations",
    title: "Operations",
    width: "power",
    says: "Live status, entry freeze, and deployment controls first.",
  },
  {
    nav: "Deploy",
    title: "Deploy",
    width: "power",
    says: "Paper-only releases stay read-only and refuse live arming.",
  },
  // Prediction markets keeps its own reading column; the owner's Width
  // decision names neither list for it.
  { nav: "Markets", title: "Markets", width: "own", says: "test forecasts with simulated capital." },
];

/** Operations' read-age line, under its subtitle, once the first read lands. */
const OPERATIONS_READ_AGE = "not exchange-candle freshness";

type Anatomy = {
  h1s: string[];
  firstHeading: string | null;
  headProblems: string[];
  titlePx: number;
  titleWeight: string;
  titleIsGradient: boolean;
  titleColor: string;
  textColor: string;
  /** The content column: main's content box. */
  columnLeft: number;
  columnRight: number;
};

/** Packs loads the catalogue and community index; fake both, loopback-only. */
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

/** Markets reads Kalshi and Polymarket through the engine; answer it here, so nothing leaves. */
async function stubPredictionMarkets(page: Page): Promise<void> {
  await page.route(
    (url) => url.pathname.startsWith("/api/v1/markets/prediction"),
    (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }),
  );
}

async function settle(page: Page): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
}

/** The h1s, the first heading and the page header's look, read from the page. */
async function readAnatomy(page: Page): Promise<Anatomy> {
  await settle(page);
  return page.evaluate(() => {
    const main = document.querySelector("main.kbot-shell__main");
    if (!main) throw new Error("shell main content is not mounted");
    const visible = (el: Element) =>
      el.checkVisibility({ visibilityProperty: true }) && el.getBoundingClientRect().height > 0;
    const alphaOf = (color: string): number => {
      if (color === "transparent") return 0;
      const slash = /\/\s*([\d.]+)(%?)\s*\)$/.exec(color);
      if (slash) return parseFloat(slash[1]) / (slash[2] ? 100 : 1);
      const rgba = /^rgba\(([^)]*)\)$/.exec(color);
      if (rgba) {
        const parts = rgba[1].split(",");
        return parts.length === 4 ? parseFloat(parts[3]) : 1;
      }
      return 1;
    };

    const h1s = Array.from(document.querySelectorAll("h1")).filter(visible);
    const headings = Array.from(
      main.querySelectorAll("h1, h2, h3, h4, h5, h6, [role='heading']"),
    ).filter(visible);
    const first = headings[0] ?? null;
    const title = main.querySelector("h1");
    if (!title) throw new Error("the view has no h1 in main");
    const head = title.closest(".kbot-shell__pagehead");
    if (!head) throw new Error("the h1 is not in the page header");

    const headStyle = getComputedStyle(head);
    const headProblems: string[] = [];
    if (alphaOf(headStyle.backgroundColor) > 0) headProblems.push(`fill ${headStyle.backgroundColor}`);
    if (headStyle.backgroundImage !== "none") headProblems.push(`image ${headStyle.backgroundImage}`);
    for (const side of ["top", "right", "bottom", "left"]) {
      const width = parseFloat(headStyle.getPropertyValue(`border-${side}-width`));
      const line = headStyle.getPropertyValue(`border-${side}-style`);
      if (width > 0 && line !== "none" && line !== "hidden") headProblems.push(`border-${side}`);
    }
    for (const corner of ["top-left", "top-right", "bottom-right", "bottom-left"]) {
      if (parseFloat(headStyle.getPropertyValue(`border-${corner}-radius`)) > 0) {
        headProblems.push(`radius ${corner}`);
      }
    }
    if (headStyle.boxShadow !== "none") headProblems.push(`shadow ${headStyle.boxShadow}`);

    const titleStyle = getComputedStyle(title);
    const clip =
      titleStyle.getPropertyValue("background-clip") ||
      titleStyle.getPropertyValue("-webkit-background-clip");
    const probe = document.createElement("span");
    probe.style.color = "var(--text)";
    main.appendChild(probe);
    const textColor = getComputedStyle(probe).color;
    probe.remove();
    const mainBox = main.getBoundingClientRect();
    const mainStyle = getComputedStyle(main);

    const describe = (el: Element | null) =>
      el ? `${el.tagName} ${(el.textContent ?? "").trim().slice(0, 60)}` : null;
    return {
      h1s: h1s.map((h1) => (h1.textContent ?? "").trim()),
      firstHeading: describe(first),
      headProblems,
      titlePx: parseFloat(titleStyle.fontSize),
      titleWeight: titleStyle.fontWeight,
      titleIsGradient: /text/.test(clip) && /gradient\(/.test(titleStyle.backgroundImage),
      titleColor: titleStyle.color,
      textColor,
      columnLeft: mainBox.left + parseFloat(mainStyle.paddingLeft),
      columnRight: mainBox.right - parseFloat(mainStyle.paddingRight),
    };
  });
}

async function openView(page: Page, view: (typeof VIEWS)[number]): Promise<void> {
  await clickNav(page, view.nav);
  if (view.mode) {
    const mode = page.getByTestId("run-mode-switch").getByRole("button", { name: view.mode, exact: true });
    await mode.click();
    await expect(mode).toHaveAttribute("aria-pressed", "true");
  }
  await expect(
    page.locator("main").getByRole("heading", { level: 1, name: view.title, exact: true }),
    `${view.nav} has opened`,
  ).toBeVisible({ timeout: 20_000 });
}

for (const viewport of VIEWPORTS) {
  test(`every view opens with one bare page header and one title size at ${viewport.name}`, async ({
    journey,
  }) => {
    test.setTimeout(180_000);
    const page = journey.page;
    await stubPackNetwork(page);
    await stubPredictionMarkets(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    const columns: Record<Width, Array<{ where: string; left: number; right: number }>> = {
      calm: [],
      power: [],
      own: [],
    };
    for (const view of VIEWS) {
      await openView(page, view);
      const where = view.mode ? `${view.nav} (${view.mode})` : view.nav;
      const anatomy = await readAnatomy(page);

      expect(anatomy.h1s, `${where}: exactly one h1`).toEqual([view.title]);
      expect(anatomy.firstHeading, `${where}: the h1 is the first heading`).toBe(`H1 ${view.title}`);
      expect(anatomy.headProblems, `${where}: the page header paints no panel`).toEqual([]);
      expect(anatomy.titlePx, `${where}: the title size`).toBe(
        viewport.phone ? TITLE_PX.phone : TITLE_PX.desktop,
      );
      expect(anatomy.titleWeight, `${where}: the title weight`).toBe("600");
      if (view.nav === "Workspace") {
        expect(anatomy.titleIsGradient, `${where}: Home's title is gradient text`).toBe(true);
      } else {
        expect(anatomy.titleIsGradient, `${where}: the title is not gradient text`).toBe(false);
        expect(anatomy.titleColor, `${where}: the title is in --text`).toBe(anatomy.textColor);
      }
      const head = page
        .locator("main .kbot-shell__pagehead")
        .filter({ has: page.getByRole("heading", { level: 1, name: view.title, exact: true }) });
      const subtitle = head.locator(".kbot-shell__pagesub");
      await expect(subtitle, `${where}: the subtitle shows`).toBeVisible();
      await expect(subtitle, `${where}: the subtitle says what it must`).toContainText(view.says);
      if (view.nav === "Operations") {
        const readAge = head.getByTestId("ops-last-read-age");
        await expect(readAge, `${where}: the read-age line shows`).toBeVisible();
        await expect(readAge, `${where}: the read-age line says what it measures`).toContainText(
          OPERATIONS_READ_AGE,
        );
      }
      columns[view.width].push({ where, left: anatomy.columnLeft, right: anatomy.columnRight });
    }

    if (!viewport.phone) {
      const [calm] = columns.calm;
      for (const column of columns.calm) {
        expect(
          [Math.round(column.left), Math.round(column.right)],
          `${column.where} shares the calm column with ${calm.where}`,
        ).toEqual([Math.round(calm.left), Math.round(calm.right)]);
      }
      expect(calm.right - calm.left, "the calm column is at most --page-column-max").toBeLessThanOrEqual(
        PAGE_COLUMN_MAX_PX + 0.5,
      );
      const viewportCentre = viewport.width / 2;
      const columnCentre = (calm.left + calm.right) / 2;
      // A classic scrollbar can take a few pixels from the right.
      expect(Math.abs(columnCentre - viewportCentre), "the calm column is centred").toBeLessThanOrEqual(10);
      for (const column of columns.power) {
        expect(
          column.right - column.left,
          `${column.where} uses the full width, wider than the calm column`,
        ).toBeGreaterThan(PAGE_COLUMN_MAX_PX + 100);
      }
    }
  });

  test(`the Strategies editor numbers its steps 1, 2, 3 in reading order at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    await expect(page.getByTestId("editor-host")).toBeVisible();
    await expect(page.locator(".kbot-strategy-editor__step").first()).toBeVisible();
    await settle(page);

    const steps = await page.evaluate(() =>
      Array.from(document.querySelectorAll(".kbot-strategy-editor__step"))
        .filter((step) => step.checkVisibility({ visibilityProperty: true }))
        .map((step) => {
          const box = step.getBoundingClientRect();
          return { label: (step.textContent ?? "").trim(), top: box.top, left: box.left };
        }),
    );
    expect(
      steps.map((step) => step.label),
      "the steps are numbered 1, 2, 3 in the page's order",
    ).toEqual(["1", "2", "3"]);
    // Read as a person does: by row, top to bottom, then left to right.
    // Steps whose tops are within a line of each other share a row.
    const reading = [...steps].sort((a, b) =>
      Math.abs(a.top - b.top) <= 16 ? a.left - b.left : a.top - b.top,
    );
    expect(
      reading.map((step) => step.label),
      "the steps read 1, 2, 3 on screen",
    ).toEqual(["1", "2", "3"]);
  });
}
