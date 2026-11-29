/**
 * Settings alignment (docs/design-system.md, contract KRELL-SIGNAL-20261010).
 *
 * In every Settings section, at 1440×900 and 390×844:
 *
 * - Desktop: labels share one left edge (the section's content edge), fields
 *   share one left edge to the right of it, help text, toggle text and radio
 *   groups start on that field edge, and headings start on the labels' edge.
 *   The field edge is the same in every section.
 * - Phone: one column. Labels, fields, help text, checkboxes and headings all
 *   start on the content edge, nothing overflows sideways, and every control
 *   is at least 44px tall.
 *
 * A one-pixel tolerance covers sub-pixel layout. Each section that has labels
 * and fields must show them, so a group that falls off the grid fails here
 * instead of passing for want of anything to measure.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900, phone: false },
  { name: "390×844", width: 390, height: 844, phone: true },
] as const;

const TOLERANCE_PX = 1;
const MIN_TOUCH_TARGET_PX = 44;
/** The field column starts at least this far right of the labels. */
const MIN_COLUMN_OFFSET_PX = 120;

/** What each Settings section shows once its data has loaded. */
const SECTION_READY: Readonly<Record<string, ReadonlyArray<{ testId: string; text?: RegExp }>>> = {
  keys: [{ testId: "keys-status-kraken" }, { testId: "keys-status-coinbase" }],
  ai: [{ testId: "ai-connect-form" }, { testId: "settings-guided-prompts" }],
  agents: [{ testId: "agents-limits-form" }, { testId: "mcp-snippet-claude-code" }],
  // M39.8: read-only tables and the limits; a fresh workstation has no usage yet.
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

/** The least each section must show on the grid. */
const MINIMUMS: Readonly<Record<string, { labels: number; fields: number; help: number; toggles: number }>> = {
  keys: { labels: 4, fields: 4, help: 0, toggles: 0 },
  ai: { labels: 3, fields: 3, help: 1, toggles: 1 },
  agents: { labels: 8, fields: 8, help: 4, toggles: 4 },
  usage: { labels: 0, fields: 0, help: 0, toggles: 0 },
  safety: { labels: 0, fields: 0, help: 0, toggles: 0 },
  trust: { labels: 3, fields: 3, help: 0, toggles: 0 },
  privacy: { labels: 0, fields: 0, help: 1, toggles: 1 },
  computer: { labels: 6, fields: 0, help: 0, toggles: 0 },
  about: { labels: 0, fields: 0, help: 0, toggles: 0 },
};

const LABELS = [
  ".kbot-settings__field-label:not(h3)",
  ".kbot-keys__label",
  ".kbot-pack-library__redeem-caption",
  ".kbot-pack-library__refund-caption",
  ".kbot-referral__label",
  ".kbot-live-wizard__row-label",
  ".kbot-settings__card-copy > strong:first-child",
].join(", ");

const FIELDS = [
  "input:not([type='checkbox']):not([type='radio']):not([type='hidden'])",
  "select",
  "textarea",
  "[role='radiogroup']",
  ".kbot-live-wizard__row-value",
].join(", ");

const HELP = ".kbot-settings__help";
const TOGGLE_TEXT =
  ".kbot-settings__card > .kbot-settings__toggle-row > .kbot-settings__toggle-copy, .kbot-settings__panel > .kbot-settings__toggle-row > .kbot-settings__toggle-copy";
const TICKS = ".kbot-settings__toggle-row > input";
const HEADINGS = "h2, h3:not(.kbot-settings__field-label), h4";
const CONTROLS =
  "button, select, textarea, summary, a.kbot-settings__link-btn, .kbot-settings__toggle-row, input:not([type='checkbox']):not([type='radio']):not([type='hidden'])";

type Edge = { what: string; left: number; right: number; height: number };
type Measure = {
  contentLeft: number;
  labels: Edge[];
  fields: Edge[];
  help: Edge[];
  toggles: Edge[];
  ticks: Edge[];
  headings: Edge[];
  controls: Edge[];
  overflowX: number;
};

async function settle(page: Page): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
}

async function measure(page: Page): Promise<Measure> {
  return page.evaluate(
    (sel) => {
      const content = document.querySelector('[data-testid="settings-content"]');
      const panel = content?.querySelector<HTMLElement>(".kbot-settings__panel");
      if (!content || !panel) throw new Error("the Settings section is not mounted");
      const style = getComputedStyle(panel);
      const panelBox = panel.getBoundingClientRect();
      const contentLeft = panelBox.left + parseFloat(style.borderLeftWidth) + parseFloat(style.paddingLeft);
      const edges = (selector: string): Edge[] =>
        Array.from(content.querySelectorAll<HTMLElement>(selector))
          .filter((el) => el.checkVisibility({ visibilityProperty: true }))
          .map((el) => {
            const box = el.getBoundingClientRect();
            const name = (el.getAttribute("data-testid") ?? el.id) || (el.textContent ?? "").trim().slice(0, 32);
            return {
              what: `${el.tagName.toLowerCase()} "${name}"`,
              left: box.left,
              right: box.right,
              height: box.height,
            };
          });
      return {
        contentLeft,
        labels: edges(sel.labels),
        fields: edges(sel.fields),
        help: edges(sel.help),
        toggles: edges(sel.toggles),
        ticks: edges(sel.ticks),
        headings: edges(sel.headings),
        controls: edges(sel.controls),
        overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      };
    },
    { labels: LABELS, fields: FIELDS, help: HELP, toggles: TOGGLE_TEXT, ticks: TICKS, headings: HEADINGS, controls: CONTROLS },
  );
}

function expectEdge(items: Edge[], expected: number, where: string, kind: string): void {
  const off = items
    .filter((item) => Math.abs(item.left - expected) > TOLERANCE_PX)
    .map((item) => `${item.what} starts at ${item.left.toFixed(1)}`);
  expect(off, `${where}: every ${kind} starts at ${expected.toFixed(1)}px`).toEqual([]);
}

for (const viewport of VIEWPORTS) {
  test(`Settings labels, fields and text share their left edges in every section at ${viewport.name}`, async ({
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

    let fieldEdge: number | null = null;
    for (const section of sections) {
      const where = `Settings → ${section} at ${viewport.name}`;
      const ready = SECTION_READY[section];
      expect(ready, `${where} has a ready marker in SECTION_READY`).toBeDefined();
      const minimum = MINIMUMS[section];
      expect(minimum, `${where} has an entry in MINIMUMS`).toBeDefined();

      await nav.getByTestId(`settings-nav-${section}`).click();
      const content = page.getByTestId("settings-content");
      await expect(content).toHaveAttribute("data-settings-section", section);
      for (const marker of ready ?? []) {
        const target = content.getByTestId(marker.testId).first();
        await expect(target, `${where}: ${marker.testId} is shown`).toBeVisible();
        if (marker.text) await expect(target).toHaveText(marker.text);
      }
      if (section === "ai") {
        // The connect wizard's provider screen (M39.11): a custom endpoint shows every field the screen has.
        await content.getByRole("radio", { name: "Custom OpenAI-compatible endpoint" }).check();
        await expect(content.getByLabel("Base URL", { exact: true })).toBeVisible();
      }
      await settle(page);

      const m = await measure(page);
      expect(m.labels.length, `${where}: labels shown`).toBeGreaterThanOrEqual(minimum?.labels ?? 0);
      expect(m.fields.length, `${where}: fields shown`).toBeGreaterThanOrEqual(minimum?.fields ?? 0);
      expect(m.help.length, `${where}: help text shown`).toBeGreaterThanOrEqual(minimum?.help ?? 0);
      expect(m.toggles.length, `${where}: toggles shown`).toBeGreaterThanOrEqual(minimum?.toggles ?? 0);
      expect(m.headings.length, `${where}: headings shown`).toBeGreaterThan(0);

      // Both sizes: headings, labels start on the section's content edge.
      expectEdge(m.headings, m.contentLeft, where, "heading");
      expectEdge(m.labels, m.contentLeft, where, "label");
      expect(m.overflowX, `${where}: the page does not scroll sideways`).toBeLessThanOrEqual(TOLERANCE_PX);

      if (viewport.phone) {
        expectEdge(m.fields, m.contentLeft, where, "field");
        expectEdge(m.help, m.contentLeft, where, "help text");
        expectEdge(m.ticks, m.contentLeft, where, "checkbox");
        const small = m.controls
          .filter((control) => control.height < MIN_TOUCH_TARGET_PX - 0.5)
          .map((control) => `${control.what} is ${control.height.toFixed(1)}px tall`);
        expect(small, `${where}: every control is at least ${MIN_TOUCH_TARGET_PX}px tall`).toEqual([]);
        continue;
      }

      // Desktop: one field edge, right of the labels and the same in every section.
      const edge = (m.fields[0] ?? m.help[0] ?? m.toggles[0])?.left;
      if (edge !== undefined) {
        fieldEdge ??= edge;
        expect(edge - m.contentLeft, `${where}: fields sit in a column right of the labels`).toBeGreaterThan(
          MIN_COLUMN_OFFSET_PX,
        );
        expectEdge(m.fields, fieldEdge, where, "field");
        expectEdge(m.help, fieldEdge, where, "help text");
        expectEdge(m.toggles, fieldEdge, where, "toggle text");
      }
    }
    if (!viewport.phone) {
      expect(fieldEdge, "at least one section shows a field column").not.toBeNull();
    }
    journey.assertGuards();
  });
}
