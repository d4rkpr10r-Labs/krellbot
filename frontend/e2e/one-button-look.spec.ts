/**
 * One button look (docs/design-system.md, "Amendment 2026-11-30",
 * Controls; contract KRELL-SIGNAL-20261010).
 *
 * At 1440×900, on Workspace home, Run, Strategies, Packs and every
 * Settings section, the visible buttons share at most five looks. A look
 * is the computed (border radius, height, background, font size) of a
 * button, so the app's few button styles each count once, wherever they
 * appear.
 *
 * What counts as a button:
 * - every `button`, `[role="button"]` and `input` of type button, submit
 *   or reset;
 * - a link (`a[href]`) only when it paints a fill or a visible border, so
 *   it reads as a button. Text-style links are links, not buttons.
 *
 * How a look is read:
 * - radius: "pill" when the largest corner radius reaches half the
 *   height (999px and a 22px radius on a 44px button look the same),
 *   otherwise the radius in whole pixels;
 * - height: the rendered height in whole pixels;
 * - background: the computed background colour, plus any background
 *   image;
 * - font size: the computed font size.
 *
 * Reads happen with reduced motion, the pointer parked off every control
 * and nothing focused, so no hover, press or transition is measured.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";

const VIEWPORT = { width: 1440, height: 900 } as const;

/** The app's few button styles: primary, secondary, destructive, compact, tab. */
const MAX_BUTTON_LOOKS = 5;

/** Each view, and what shows once its data has loaded. */
const VIEWS = [
  { view: "home", ready: ["app-home-first-viewport"] },
  // A fresh home lands on Guided Run's first step, with no strategy yet.
  { view: "workstation", ready: ["run-mode-switch", "run-guided-strategies-empty"] },
  { view: "strategies", ready: ["library-toggle", "editor-host"] },
  { view: "packs", ready: ["packs-view"] },
] as const;

/**
 * What each Settings section shows once its data has loaded (the same
 * markers as flat-surfaces.spec.ts). A section added to the nav without
 * an entry here fails loudly, so it is covered.
 */
const SECTION_READY: Readonly<Record<string, ReadonlyArray<string>>> = {
  keys: ["keys-status-kraken", "keys-status-coinbase"],
  ai: ["ai-connect-form"],
  agents: ["agents-limits-form", "mcp-snippet-claude-code"],
  usage: ["usage-today", "usage-month", "usage-limits"],
  safety: ["live-wizard-welcome"],
  trust: ["entitlements-state", "referral-receipt-count"],
  privacy: ["settings-telemetry-status"],
  computer: ["settings-local-control-telemetry", "settings-local-control-remote-scope-toggle"],
  about: ["app-home-about-version"],
};

type Sample = { look: string; where: string };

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

/** Park the pointer and focus, then wait for fonts and two frames. */
async function settle(page: Page): Promise<void> {
  await page.mouse.move(VIEWPORT.width - 1, VIEWPORT.height - 1);
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur();
  });
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
}

/** The look of every visible button on the page, with a label for each. */
async function buttonLooks(page: Page, where: string): Promise<Sample[]> {
  await settle(page);
  return page.evaluate((view) => {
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
    const sides = ["top", "right", "bottom", "left"] as const;
    const corners = ["top-left", "top-right", "bottom-right", "bottom-left"] as const;
    const px = (value: string, basis: number): number =>
      value.trim().endsWith("%") ? (parseFloat(value) / 100) * basis : parseFloat(value);

    const styledAsButton = (el: Element): boolean => {
      const style = getComputedStyle(el);
      if (alphaOf(style.backgroundColor) > 0 || style.backgroundImage !== "none") return true;
      return sides.some((side) => {
        const width = parseFloat(style.getPropertyValue(`border-${side}-width`));
        const line = style.getPropertyValue(`border-${side}-style`);
        const color = style.getPropertyValue(`border-${side}-color`);
        return width > 0 && line !== "none" && line !== "hidden" && alphaOf(color) > 0;
      });
    };

    const candidates = Array.from(
      document.querySelectorAll(
        "button, [role='button'], input[type='button'], input[type='submit'], input[type='reset'], a[href]",
      ),
    ).filter((el) => !el.matches("a[href]:not([role='button'])") || styledAsButton(el));

    const samples: { look: string; where: string }[] = [];
    for (const el of candidates) {
      if (!el.checkVisibility({ visibilityProperty: true, opacityProperty: false })) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      const style = getComputedStyle(el);
      const height = Math.round(rect.height);
      const radius = Math.max(
        ...corners.map((corner) =>
          px(style.getPropertyValue(`border-${corner}-radius`).split(" ")[0], Math.min(rect.width, rect.height)),
        ),
      );
      const shape = radius >= rect.height / 2 - 0.5 ? "pill" : `${Math.round(radius)}px`;
      const background =
        style.backgroundColor + (style.backgroundImage !== "none" ? ` ${style.backgroundImage}` : "");
      const look = `radius ${shape} · height ${height}px · background ${background} · font ${style.fontSize}`;
      const testId = el.getAttribute("data-testid");
      const firstClass = (el.getAttribute("class") ?? "").trim().split(/\s+/)[0];
      const name = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 32);
      samples.push({
        look,
        where: `${view}: ${el.tagName.toLowerCase()}${firstClass ? `.${firstClass}` : ""}${testId ? `[${testId}]` : ""} "${name}"`,
      });
    }
    return samples;
  }, where);
}

test(`buttons on Workspace home, Run, Strategies, Packs and Settings share at most ${MAX_BUTTON_LOOKS} looks at 1440×900`, async ({
  journey,
}, testInfo) => {
  const page = journey.page;
  await stubPackNetwork(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize(VIEWPORT);
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);

  const samples: Sample[] = [];
  const base = journey.workstation.baseURL.replace(/\/$/, "");

  for (const { view, ready } of VIEWS) {
    await page.goto(`${base}/?view=${view}`);
    await journey.waitForSessionReady(page);
    await expect(page).toHaveURL(new RegExp(`[?&]view=${view}(&|$)`));
    for (const testId of ready) {
      await expect(page.getByTestId(testId), `${view} has loaded`).toBeVisible({ timeout: 20_000 });
    }
    samples.push(...(await buttonLooks(page, view)));
  }

  await page.goto(`${base}/?view=settings`);
  await journey.waitForSessionReady(page);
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
    for (const testId of ready ?? []) {
      await expect(content.getByTestId(testId), `Settings → ${section} has loaded`).toBeVisible();
    }
    samples.push(...(await buttonLooks(page, `settings/${section}`)));
  }

  const looks = new Map<string, string[]>();
  for (const sample of samples) {
    looks.set(sample.look, [...(looks.get(sample.look) ?? []), sample.where]);
  }
  const inventory = [...looks.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .map(([look, where]) => {
      const seen = [...new Set(where)];
      return `${look}\n    ${where.length} button(s), e.g. ${seen.slice(0, 4).join("; ")}`;
    })
    .join("\n");
  await testInfo.attach("button-looks", { body: Buffer.from(inventory), contentType: "text/plain" });
  console.log(`${looks.size} distinct button looks across ${samples.length} buttons:\n${inventory}`);

  expect(samples.length, "the five views show buttons").toBeGreaterThan(0);
  expect(
    looks.size,
    `at most ${MAX_BUTTON_LOOKS} button looks, got ${looks.size}:\n${inventory}`,
  ).toBeLessThanOrEqual(MAX_BUTTON_LOOKS);
  journey.assertGuards();
});
