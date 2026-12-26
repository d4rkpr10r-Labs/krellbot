/**
 * Flat surfaces on Workspace home, Settings, Run, Strategies, Packs, Krell
 * and Operations (docs/design-system.md, "Shell composition", contract
 * KRELL-SIGNAL-20261010).
 *
 * At 1440×900 and 390×844 this pins:
 *
 * 1. Surface depth. Walking the DOM under <main>, no ancestor chain holds
 *    more than two elements that each paint their own background, a
 *    visible border and a border-radius > 0, and at most one of them is
 *    not a control: the panel, then a control inside it. Status chips and
 *    pills, fully rounded ends, are not surfaces.
 * 2. The page gradient. It lives on a fixed layer behind the shell
 *    (`.kbot-shell::before`), not on a `background-attachment: fixed`
 *    root. Scrolled to the top and to the bottom of the page, no opaque
 *    surface (an opaque fill, or an opaque background image) sits between
 *    the bottom-centre of the viewport and the shell root. Controls and
 *    read-only code fields keep their solid field colour; they are not
 *    surfaces. The bottom rows of the viewport change when the gradient is
 *    removed and come back when it is restored, so the gradient really
 *    shows at the bottom of the page.
 * 3. Balance. With the starter chooser closed, the home hero sits at the
 *    optical centre of the space under the brand bar, not pinned to the
 *    top over an empty viewport.
 * 4. Touch targets. On the phone, every control on home and in the
 *    starter chooser is at least 44px tall.
 *
 * The other views are walked as they first open and again with everything
 * they fold away opened: Run in its default Guided mode, Strategies fresh,
 * with a starter open and with its Library open, and every Operations
 * section expanded.
 *
 * Fresh guarded workstation per test; the shell suites seed a dismissed
 * wizard, the armed home goes through the real first-run wizard.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900, phone: false },
  { name: "390×844", width: 390, height: 844, phone: true },
] as const;

/** The page, then one panel: at most a panel and a control inside it. */
const MAX_SURFACE_DEPTH = 2;
/** Of those, only the panel may be something other than a control. */
const MAX_PANEL_DEPTH = 1;
/** Narrow layouts keep >=44px targets (docs/ui-density.md). */
const MIN_TOUCH_TARGET_PX = 44;
/**
 * Share of the empty height under the brand bar that sits above the
 * closed home's hero: the optical centre is a little above the middle.
 */
const HERO_SPACE_ABOVE = { min: 0.3, max: 0.5 } as const;

/**
 * What each Settings section shows once its data has loaded. A section
 * added to the nav without an entry here fails loudly, so it is covered.
 */
const SECTION_READY: Readonly<Record<string, ReadonlyArray<{ testId: string; text?: RegExp }>>> = {
  keys: [{ testId: "keys-status-kraken" }, { testId: "keys-status-coinbase" }],
  // A fresh workstation has no AI connection, so the connect form shows.
  ai: [{ testId: "ai-connect-form" }],
  agents: [{ testId: "agents-limits-form" }, { testId: "mcp-snippet-claude-code" }],
  // M39.8: a fresh workstation has no usage yet, so both windows say so; the limits show.
  usage: [{ testId: "usage-today" }, { testId: "usage-month" }, { testId: "usage-limits" }],
  safety: [{ testId: "live-wizard-welcome" }],
  trust: [{ testId: "entitlements-state" }, { testId: "referral-receipt-count" }],
  privacy: [{ testId: "settings-telemetry-status", text: /^Status:/ }],
  computer: [
    { testId: "settings-local-control-telemetry", text: /^Telemetry: (On|Off)/ },
    { testId: "settings-local-control-remote-scope-toggle" },
  ],
  about: [{ testId: "app-home-about-version" }],
};

/** A further state of a view: how to open it, and what shows once it has. */
type ViewState = { name: string; open: (page: Page) => Promise<void> };

/**
 * The other views, each opened from the brand bar. `ready` is what shows
 * once the view has loaded; `states` are walked after its first state, in
 * order, without leaving the view.
 */
const VIEWS: ReadonlyArray<{ nav: string; ready: ReadonlyArray<string>; states: ReadonlyArray<ViewState> }> = [
  {
    // A fresh workstation opens Run in Guided mode, on its first step.
    nav: "Run",
    ready: ["run-mode-switch", "run-guided"],
    states: [{ name: "with its sections open", open: openFolded }],
  },
  {
    nav: "Strategies",
    ready: ["library-toggle", "editor-host", "starter-picker", "strategy-explanation"],
    states: [
      {
        name: "with a starter open",
        open: async (page) => {
          await page
            .locator('[data-testid^="starter-picker-item-"]')
            .first()
            .getByRole("button")
            .click();
          await expect(page.getByTestId("strategy-explanation-metadata")).toBeVisible();
          await expect(page.getByTestId("strategy-explanation-indicators")).toBeVisible();
        },
      },
      {
        name: "with its Library open",
        open: async (page) => {
          await page.getByTestId("library-toggle").click();
          await expect(page.getByTestId("library-toggle")).toHaveAttribute("aria-expanded", "true");
          await openFolded(page);
        },
      },
    ],
  },
  {
    nav: "Packs",
    ready: ["packs-view"],
    states: [
      {
        name: "with its sections open",
        open: async (page) => {
          await openFolded(page);
          await expect(page.getByTestId("packs-lanes")).toBeVisible();
        },
      },
    ],
  },
  { nav: "Krell", ready: ["krell-view"], states: [] },
  {
    nav: "Operations",
    ready: ["operations-view", "ops-deployments-panel", "ops-alerts-panel"],
    states: [
      {
        name: "with every section open",
        open: async (page) => {
          await openFolded(page);
          for (const testId of ["ops-notifications", "ops-live-authorization", "ops-acknowledged-alerts"]) {
            await expect(page.getByTestId(testId)).toBeVisible();
          }
        },
      },
    ],
  },
];

type SurfaceDepth = { depth: number; chain: string[]; panelDepth: number; panelChain: string[] };

/** Open every folded disclosure and details under <main>, until none is left. */
async function openFolded(page: Page): Promise<void> {
  const folded = page.locator(
    'main button.kbot-disclosure__summary[aria-expanded="false"]:visible, main details:not([open]) > summary:visible',
  );
  for (let opened = 0; (await folded.count()) > 0; opened += 1) {
    expect(opened, "every folded section opens").toBeLessThan(40);
    await folded.first().click();
  }
}

/**
 * Packs loads the signed catalogue and the community index on mount, which
 * the journey network guard would refuse. Fake both, loopback-only, the
 * way packs-browse-install.spec.ts does.
 */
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

async function settle(page: Page): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
}

/**
 * Deepest chains of bordered, backgrounded, rounded elements under
 * <main>: all of them, and those that are not controls.
 */
async function deepestSurfaceChains(page: Page): Promise<SurfaceDepth> {
  return page.evaluate(() => {
    const main = document.querySelector("main.kbot-shell__main");
    if (!main) throw new Error("shell main content is not mounted");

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
    const px = (value: string, basis: number): number =>
      value.trim().endsWith("%") ? (parseFloat(value) / 100) * basis : parseFloat(value);
    const sides = ["top", "right", "bottom", "left"] as const;
    const corners = ["top-left", "top-right", "bottom-right", "bottom-left"] as const;
    // Controls keep their own chrome inside a panel (docs/design-system.md,
    // Surfaces): buttons, links, fields and read-only code fields.
    const CONTROL =
      "button, a[href], input, select, textarea, summary, [role='button'], pre, code";

    const isSurface = (el: Element): boolean => {
      if (!el.checkVisibility({ visibilityProperty: true })) return false;
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return false;
      const style = getComputedStyle(el);
      const background =
        alphaOf(style.backgroundColor) > 0 || style.backgroundImage !== "none";
      const border = sides.some((side) => {
        const width = parseFloat(style.getPropertyValue(`border-${side}-width`));
        const line = style.getPropertyValue(`border-${side}-style`);
        const color = style.getPropertyValue(`border-${side}-color`);
        return width > 0 && line !== "none" && line !== "hidden" && alphaOf(color) > 0;
      });
      const shortSide = Math.min(rect.width, rect.height);
      const radius = Math.max(
        ...corners.map((corner) =>
          px(style.getPropertyValue(`border-${corner}-radius`).split(" ")[0], shortSide),
        ),
      );
      // Chips and pills (fully rounded ends) are not surfaces.
      const pill = radius >= rect.height / 2 - 0.5;
      return background && border && radius > 0 && !pill;
    };

    const describe = (el: Element): string => {
      const testId = el.getAttribute("data-testid");
      const firstClass = (el.getAttribute("class") ?? "").trim().split(/\s+/)[0];
      return (
        el.tagName.toLowerCase() +
        (firstClass ? `.${firstClass}` : "") +
        (testId ? `[${testId}]` : "")
      );
    };

    let deepest: string[] = [];
    let deepestPanels: string[] = [];
    const walk = (el: Element, chain: string[], panels: string[]): void => {
      const surface = isSurface(el);
      const next = surface ? [...chain, describe(el)] : chain;
      const nextPanels = surface && !el.matches(CONTROL) ? [...panels, describe(el)] : panels;
      if (next.length > deepest.length) deepest = next;
      if (nextPanels.length > deepestPanels.length) deepestPanels = nextPanels;
      for (const child of Array.from(el.children)) walk(child, next, nextPanels);
    };
    for (const child of Array.from(main.children)) walk(child, [], []);
    return {
      depth: deepest.length,
      chain: deepest,
      panelDepth: deepestPanels.length,
      panelChain: deepestPanels,
    };
  });
}

async function expectFlat(page: Page, where: string): Promise<void> {
  await settle(page);
  const { depth, chain, panelDepth, panelChain } = await deepestSurfaceChains(page);
  expect(
    depth,
    `${where}: at most ${MAX_SURFACE_DEPTH} nested surfaces, got ${chain.join(" > ")}`,
  ).toBeLessThanOrEqual(MAX_SURFACE_DEPTH);
  expect(
    panelDepth,
    `${where}: no bordered, filled box inside a panel, got ${panelChain.join(" > ")}`,
  ).toBeLessThanOrEqual(MAX_PANEL_DEPTH);
}

/** The page gradient layer, and the first opaque element above it at the bottom-centre. */
async function bottomCover(page: Page): Promise<{
  rootCoversViewport: boolean;
  fieldHasGradient: boolean;
  fieldIsFixedLayer: boolean;
  rootAttachmentFixed: boolean;
  opaque: string | null;
}> {
  return page.evaluate(() => {
    const root = document.querySelector<HTMLElement>('[data-testid="kbot-shell"]');
    if (!root) throw new Error("shell root is not mounted");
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
    // An image layer is a slab when nothing shows through it: a url()
    // image, or a gradient whose every colour stop is opaque. A gradient
    // with a translucent stop (the panels' faint light) lets the page
    // gradient through.
    const COLOR = /(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([^()]*\)|\btransparent\b/g;
    const opaqueImage = (image: string): boolean => {
      if (image === "none") return false;
      if (/\burl\(|image-set\(|element\(|cross-fade\(/.test(image)) return true;
      const layers = image.split(/,\s*(?=(?:repeating-)?(?:linear|radial|conic)-gradient\()/);
      return layers.some((layer) => {
        const stops = layer.match(COLOR) ?? [];
        return stops.length > 0 && stops.every((stop) => alphaOf(stop) >= 0.98);
      });
    };
    // Controls and read-only code fields keep a solid field colour by design
    // (docs/design-system.md, Surfaces); they are not surfaces.
    const FIELD = "input, select, textarea, button, pre, code";
    const x = Math.round(window.innerWidth / 2);
    const y = window.innerHeight - 4;
    const hit = document.elementFromPoint(x, y);
    let opaque: string | null = null;
    for (let el = hit; el && el !== root; el = el.parentElement) {
      if (el.matches(FIELD) || el.closest(FIELD)) continue;
      const style = getComputedStyle(el);
      if (alphaOf(style.backgroundColor) >= 0.98 || opaqueImage(style.backgroundImage)) {
        const testId = el.getAttribute("data-testid");
        opaque = `${el.tagName.toLowerCase()}.${el.className}${testId ? `[${testId}]` : ""}`;
        break;
      }
    }
    const rect = root.getBoundingClientRect();
    const field = getComputedStyle(root, "::before");
    return {
      // One pixel of slack for a fractional root height at the scroll end.
      rootCoversViewport:
        hit !== null &&
        root.contains(hit) &&
        rect.top <= 1 &&
        rect.bottom >= window.innerHeight - 1,
      fieldHasGradient: /gradient\(/.test(field.backgroundImage),
      fieldIsFixedLayer:
        field.content !== "none" &&
        field.position === "fixed" &&
        ["top", "right", "bottom", "left"].every((side) => field.getPropertyValue(side) === "0px") &&
        field.zIndex === "-1" &&
        field.pointerEvents === "none",
      rootAttachmentFixed: /fixed/.test(getComputedStyle(root).backgroundAttachment),
      opaque,
    };
  });
}

async function expectGradientAtBottom(page: Page, where: string): Promise<void> {
  for (const scroll of ["top", "bottom"] as const) {
    await page.evaluate((to) => {
      window.scrollTo(0, to === "top" ? 0 : document.documentElement.scrollHeight);
    }, scroll);
    await settle(page);
    const label = `${where}, scrolled to the ${scroll}`;

    const cover = await bottomCover(page);
    expect(cover.fieldHasGradient, `${label}: the page field paints the gradient`).toBe(true);
    expect(
      cover.fieldIsFixedLayer,
      `${label}: the gradient is a fixed layer behind the shell, not a scrolling background`,
    ).toBe(true);
    expect(
      cover.rootAttachmentFixed,
      `${label}: the shell root has no background-attachment: fixed`,
    ).toBe(false);
    expect(cover.rootCoversViewport, `${label}: the shell root reaches the viewport bottom`).toBe(
      true,
    );
    expect(cover.opaque, `${label}: no opaque surface hides the gradient`).toBeNull();

    // Three captures of the bottom rows: with the gradient, without it,
    // and with it restored. The rows change when it goes and return when
    // it comes back, so the difference is the gradient and nothing else.
    const viewport = page.viewportSize();
    if (!viewport) throw new Error("viewport size is not set");
    const clip = { x: 0, y: viewport.height - 8, width: viewport.width, height: 8 };
    const shot = () => page.screenshot({ clip, animations: "disabled", caret: "hide" });
    const withGradient = await shot();
    const fieldOff = await page.addStyleTag({
      content: '[data-testid="kbot-shell"]::before { background-image: none !important; }',
    });
    const withoutGradient = await shot();
    await fieldOff.evaluate((style) => {
      (style as Element).remove();
    });
    const restored = await shot();
    expect(
      withGradient.equals(withoutGradient),
      `${label}: the page gradient shows at the bottom of the viewport`,
    ).toBe(false);
    expect(
      restored.equals(withGradient),
      `${label}: the bottom rows come back when the gradient is restored`,
    ).toBe(true);
  }
  await page.evaluate(() => {
    window.scrollTo(0, 0);
  });
}

/** Closed home: the hero sits at the optical centre under the brand bar. */
async function expectBalancedHero(page: Page, where: string): Promise<void> {
  await settle(page);
  const space = await page.evaluate(() => {
    const header = document.querySelector(".kbot-shell__header");
    const hero = document.querySelector('[data-testid="app-home-first-viewport"]');
    if (!header || !hero) throw new Error("brand bar or home hero is not mounted");
    const top = header.getBoundingClientRect().bottom;
    const box = hero.getBoundingClientRect();
    return { above: box.top - top, below: window.innerHeight - box.bottom };
  });
  expect(space.below, `${where}: the hero fits in the first viewport`).toBeGreaterThan(0);
  const share = space.above / (space.above + space.below);
  expect(
    share,
    `${where}: the hero sits balanced under the brand bar (${Math.round(space.above)}px above, ${Math.round(space.below)}px below)`,
  ).toBeGreaterThanOrEqual(HERO_SPACE_ABOVE.min);
  expect(
    share,
    `${where}: the hero sits at or above the middle (${Math.round(space.above)}px above, ${Math.round(space.below)}px below)`,
  ).toBeLessThanOrEqual(HERO_SPACE_ABOVE.max);
}

/** Phone: every visible control under Workspace home is at least 44px tall. */
async function expectTouchTargets(page: Page, where: string): Promise<void> {
  await settle(page);
  const small = await page.evaluate((min) => {
    const home = document.querySelector('[data-testid="app-home"]');
    if (!home) throw new Error("Workspace home is not mounted");
    const controls = home.querySelectorAll(
      "button, a[href], input:not([type='hidden']), select, textarea, summary, [role='button']",
    );
    return Array.from(controls)
      .filter((el) => el.checkVisibility({ visibilityProperty: true }))
      .map((el) => ({
        what:
          el.tagName.toLowerCase() +
          (el.getAttribute("data-testid") ? `[${el.getAttribute("data-testid")}]` : "") +
          ` "${(el.textContent ?? "").trim().slice(0, 40)}"`,
        height: el.getBoundingClientRect().height,
      }))
      .filter((control) => control.height < min - 0.5)
      .map((control) => `${control.what} is ${control.height.toFixed(1)}px`);
  }, MIN_TOUCH_TARGET_PX);
  expect(small, `${where}: every control is at least ${MIN_TOUCH_TARGET_PX}px tall`).toEqual([]);
}

for (const viewport of VIEWPORTS) {
  test(`Workspace home and its starter chooser stay two surfaces deep over a full-viewport gradient at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await expect(page.getByTestId("app-home-first-viewport")).toBeVisible();

    await expectFlat(page, "Workspace home");
    await expectGradientAtBottom(page, "Workspace home");
    await expectBalancedHero(page, "Workspace home");
    if (viewport.phone) await expectTouchTargets(page, "Workspace home");

    await page.getByTestId("app-home-cta-paper").click();
    await expect(page.getByTestId("paper-starter-chooser")).toBeVisible();
    await expect(page.locator('[data-testid^="starter-picker-item-"]').first()).toBeVisible();
    await expectFlat(page, "Workspace home starter chooser");
    await expectGradientAtBottom(page, "Workspace home starter chooser");
    if (viewport.phone) await expectTouchTargets(page, "Workspace home starter chooser");
  });

  test(`every Settings section stays two surfaces deep over a full-viewport gradient at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Settings");
    await expect(page.getByTestId("settings-view")).toBeVisible();

    const nav = page.getByTestId("settings-section-nav");
    const sections = await nav
      .locator('[data-testid^="settings-nav-"]')
      .evaluateAll((items) =>
        items.map((item) => item.getAttribute("data-testid")?.replace("settings-nav-", "") ?? ""),
      );
    expect(sections.length, "Settings lists its sections").toBeGreaterThan(0);

    for (const section of sections) {
      const ready = SECTION_READY[section];
      expect(ready, `Settings → ${section} has a ready marker in SECTION_READY`).toBeDefined();
      await nav.getByTestId(`settings-nav-${section}`).click();
      const content = page.getByTestId("settings-content");
      await expect(content).toHaveAttribute("data-settings-section", section);
      for (const marker of ready ?? []) {
        const element = content.getByTestId(marker.testId);
        await expect(element, `Settings → ${section} has loaded`).toBeVisible();
        if (marker.text) await expect(element).toHaveText(marker.text);
      }
      await expectFlat(page, `Settings → ${section}`);
      await expectGradientAtBottom(page, `Settings → ${section}`);
    }
  });

  test(`Run, Strategies, Packs, Krell and Operations stay two surfaces deep over a full-viewport gradient at ${viewport.name}`, async ({
    journey,
  }) => {
    test.setTimeout(240_000);
    const page = journey.page;
    await stubPackNetwork(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);

    for (const view of VIEWS) {
      await clickNav(page, view.nav);
      for (const testId of view.ready) {
        await expect(page.getByTestId(testId), `${view.nav} has loaded`).toBeVisible({
          timeout: 20_000,
        });
      }
      if (view.nav === "Operations") {
        // The first health push adds a timestamp in the bottom eight pixels
        // at 1440×900. Wait for that reading before taking the three shots.
        await expect(page.getByTestId("ops-health-connection")).toHaveText("Live");
        await expect(page.getByTestId("ops-paper-health")).toContainText("Read at");
      }
      await expectFlat(page, view.nav);
      await expectGradientAtBottom(page, view.nav);
      for (const state of view.states) {
        await state.open(page);
        await expectFlat(page, `${view.nav} ${state.name}`);
        await expectGradientAtBottom(page, `${view.nav} ${state.name}`);
      }
    }
  });
}

test.describe("after the first-run wizard arms a paper strategy", () => {
  test.use({ wizardColdOpen: "fresh" });

  for (const viewport of VIEWPORTS) {
    test(`the running-paper home stays two surfaces deep over a full-viewport gradient at ${viewport.name}`, async ({
      journey,
    }) => {
      const page = journey.page;
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.goto(journey.workstation.baseURL);

      const wizard = page.getByTestId("first-run-wizard");
      const primary = page.getByTestId("first-run-wizard-primary");
      await expect(wizard).toHaveAttribute("data-wizard-step", "welcome");
      await primary.click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "choose");
      await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "start_paper");
      await primary.click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "status");
      await primary.click();
      await expect(wizard).toHaveAttribute("data-wizard-step", "win");
      await primary.click();
      await journey.waitForSessionReady(page);

      await expect(page.getByTestId("app-home-active-paper")).toBeVisible({ timeout: 15_000 });
      // Open Krellbot opens Home with no setup tour over it (M41.1).
      await expect(page.getByTestId("workspace-setup-tour")).toHaveCount(0);

      await expectFlat(page, "Workspace home with a running paper strategy");
      await expectGradientAtBottom(page, "Workspace home with a running paper strategy");
      await expectBalancedHero(page, "Workspace home with a running paper strategy");
      if (viewport.phone) {
        await expectTouchTargets(page, "Workspace home with a running paper strategy");
      }
    });
  }
});
