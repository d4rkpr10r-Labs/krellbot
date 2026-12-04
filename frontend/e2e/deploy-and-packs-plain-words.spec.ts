/**
 * Deploy and Packs in plain words (M41.16), rendered at 1440×900 and
 * 390×844 against the real guarded workstation:
 * - Deploy's venues are a two-column table that fits the page, and the
 *   guardrails read as sentences, with the exact codes in Details.
 * - Packs opens with one sentence; the lanes sit in "How packs work", and
 *   a catalogue that can't be reached offers Try again.
 * The guardrails come from the real engine (a paper-only release, so live
 * is refused). The pack catalogue and community index are route fakes, so
 * nothing leaves loopback.
 */
import { test, expect } from "./journey-harness/journey-harness";
import type { Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

const CATALOGUE = {
  schema_version: "1",
  catalogue_version: "1",
  updated: "2026-11-16T00:00:00Z",
  packs: [
    {
      id: "free-dual-ma",
      label: "Free Dual MA",
      description: "Educational free pack",
      version: "1.0.0",
      tier: "free",
      permissions: [],
    },
  ],
};

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

/** The catalogue fails until `reachable.value` turns true. */
async function stubPackApis(page: Page, reachable: { value: boolean }): Promise<void> {
  await page.route("**/api/v1/catalogue", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    if (!reachable.value) {
      await route.fulfill({ status: 503, contentType: "application/json", body: "{}" });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(CATALOGUE),
    });
  });
  await page.route("**/api/v1/packs", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });
  await page.route("**/api/v1/community/index", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "1",
        index_url: "",
        packs: [],
        fetched_at: null,
      }),
    });
  });
}

/** Text a person sees without opening a disclosure. */
async function visibleText(page: Page, testId: string): Promise<string> {
  return page.getByTestId(testId).evaluate((element) => {
    const copy = element.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("details").forEach((details) => details.remove());
    return copy.textContent ?? "";
  });
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

for (const viewport of VIEWPORTS) {
  test(`Deploy lists venues in a table and guardrails in sentences at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Deploy");

    const table = page.getByTestId("live-preflight-paper-only-venues");
    await expect(table).toBeVisible();
    await expect(table.locator("tbody tr")).toHaveCount(18);
    await expect(table.locator("thead th")).toHaveText(["Venue", "Live status"]);
    await expect(page.getByTestId("live-preflight-venue-kraken")).toContainText(
      "Qualified for live trading",
    );
    await expect(page.getByTestId("live-preflight-venue-binance")).toContainText(
      "Paper only: not qualified for live trading",
    );
    const fits = await table.evaluate((element) => {
      const panel = element.closest('[data-testid="live-preflight-panel"]') as HTMLElement;
      return element.getBoundingClientRect().right <= panel.getBoundingClientRect().right + 1;
    });
    expect(fits).toBe(true);

    const verdict = page.getByTestId("live-guardrails-ok");
    await expect(verdict).toHaveText("Not ready: live trading is off in this release.");
    const shown = await visibleText(page, "live-guardrails-result");
    expect(shown).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    expect(shown).not.toMatch(/ok: (true|false)/);
    const details = page.getByTestId("live-guardrails-details");
    await expect(details).not.toHaveAttribute("open", /.*/);
    await details.locator("summary").click();
    await expect(page.getByTestId("live-guardrails-code-paper_only_rail")).toHaveText(
      "live_disabled_paper_only_release",
    );

    await expectNoSidewaysScroll(page);
    journey.assertGuards();
  });

  test(`Packs opens with one sentence and offers Try again at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    const reachable = { value: false };
    await stubPackApis(page, reachable);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(`${journey.workstation.baseURL.replace(/\/$/, "")}/?view=packs`);
    await journey.waitForSessionReady(page);

    await expect(page.getByTestId("packs-view")).toBeVisible();
    await expect(page.locator(".kbot-packs-view__lede")).toHaveText(
      "Add ready-made strategies to your library from the signed catalogue or the community index.",
    );
    const how = page.getByTestId("packs-how-packs-work");
    await expect(how.locator("summary")).toHaveText("How packs work");
    await expect(page.getByTestId("packs-lanes")).toBeHidden();

    const error = page.getByTestId("pack-catalogue-error");
    await expect(error).toContainText(
      "Couldn't reach the pack catalogue. Packs you've installed still work.",
    );
    await expect(page.getByTestId("pack-catalogue-error-detail")).toBeHidden();
    await expectNoSidewaysScroll(page);

    reachable.value = true;
    await page.getByTestId("pack-catalogue-retry").click();
    await expect(page.getByTestId("pack-catalogue-list")).toBeVisible();
    await expect(error).toHaveCount(0);

    await how.locator("summary").click();
    await expect(page.getByTestId("packs-lanes")).toBeVisible();
    await expectNoSidewaysScroll(page);
    journey.assertGuards();
  });
}
