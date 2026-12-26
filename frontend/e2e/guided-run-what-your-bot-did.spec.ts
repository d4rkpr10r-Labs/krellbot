/**
 * Guided Run's "What your bot did and why" (M41), at 1440×900 and 390×844,
 * against the real guarded workstation. The first-run wizard arms the
 * shipped Dual moving average starter on Kraken's BTC/USD as a paper run on
 * this computer.
 *
 * - Before any market check the panel says so in plain words, labelled
 *   paper once, from the engine's own forward ledger.
 * - With checks, it lists them newest first, one plain sentence each in the
 *   person's local time, a reason only where the record carries one, and the
 *   exact record in a closed Details. These checks are scripted: the engine's
 *   ledger read (`GET /api/v1/paper/ledger`) and health read are answered
 *   with the real run's arm and three quiet market checks after it, the way
 *   they read once the hourly check has run. They are fixture data, never
 *   market performance.
 * - On a desktop the panel sits in the right column beside the run; on a
 *   phone, under the run and its actions. No screen scrolls sideways, and the
 *   panel sends no write.
 *
 * Set WHAT_YOUR_BOT_DID_SHOTS_DIR to also write screenshots.
 */
import fs from "node:fs";
import path from "node:path";
import type { Locator, Page, Request } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const SLUG = "starter-dual-ma-crossover";
const SYMBOL = "XXBTZUSD";
const TITLE = "What your bot did and why";
const EMPTY =
  "Your bot hasn't checked the market yet. Each check will show up here with what it did and why.";
const SHOTS = process.env.WHAT_YOUR_BOT_DID_SHOTS_DIR?.trim() || "";
const HOUR = 3600;

const VIEWPORTS = [
  { name: "1440×900", slug: "1440", width: 1440, height: 900, desktop: true },
  { name: "390×844", slug: "390", width: 390, height: 844, desktop: false },
] as const;

type LedgerEvent = {
  ts: number;
  kind: string;
  venue: string;
  pack: string;
  pair: string | null;
  detail: Record<string, unknown>;
};

async function shot(page: Page, name: string): Promise<void> {
  if (!SHOTS) {
    return;
  }
  fs.mkdirSync(SHOTS, { recursive: true });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await page.screenshot({ path: path.join(SHOTS, name), fullPage: true });
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

/** Arm the shipped starter on Kraken through the wizard, then leave it. */
async function armStarter(page: Page): Promise<void> {
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "welcome");
  await page.getByTestId("first-run-wizard-primary").click();
  await page.getByTestId("first-run-wizard-market").selectOption("kraken");
  await page.getByTestId(`first-run-wizard-use-${SLUG}`).click();
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "start_paper");
  await page.getByTestId("first-run-wizard-primary").click();
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "status");
  await page.getByRole("button", { name: "Looks good" }).click();
  await page.getByRole("button", { name: "Open Krellbot" }).click();
  await expect(page.getByTestId("first-run-wizard")).toHaveCount(0);
  const skipTour = page.getByRole("button", { name: "Skip tour" });
  if (await skipTour.waitFor({ state: "visible", timeout: 2_000 }).then(() => true, () => false)) {
    await skipTour.click();
  }
}

/** Every request that isn't a read, from now on. */
function watchWrites(page: Page): string[] {
  const writes: string[] = [];
  page.on("request", (request: Request) => {
    if (request.method() !== "GET" && request.method() !== "HEAD") {
      writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
    }
  });
  return writes;
}

/** The panel on the watch step, with its title and one paper label. */
async function openPanel(page: Page): Promise<Locator> {
  await clickNav(page, "Run");
  const running = page.getByTestId("run-guided-running");
  await expect(running.getByTestId("run-guided-watch-strategy")).toBeVisible();
  const panel = running.getByTestId("run-guided-activity");
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading", { name: TITLE, exact: true })).toBeVisible();
  await expect(panel.getByText("Paper · simulated", { exact: true })).toHaveCount(1);
  return panel;
}

/** Beside the run on a desktop; under the run and its actions on a phone. */
async function expectPlaced(page: Page, panel: Locator, desktop: boolean): Promise<void> {
  const running = page.getByTestId("run-guided-running");
  const facts = running.locator(".kbot-guided-run__facts");
  const link = running.getByTestId("run-guided-advanced-link");
  const [panelBox, factsBox, linkBox] = await Promise.all([panel.boundingBox(), facts.boundingBox(), link.boundingBox()]);
  expect(panelBox && factsBox && linkBox).toBeTruthy();
  if (!panelBox || !factsBox || !linkBox) return;
  if (desktop) {
    expect(panelBox.x).toBeGreaterThanOrEqual(factsBox.x + factsBox.width);
    expect(panelBox.y).toBeLessThan(factsBox.y + factsBox.height);
  } else {
    expect(panelBox.y).toBeGreaterThanOrEqual(linkBox.y + linkBox.height);
    expect(Math.abs(panelBox.x - factsBox.x)).toBeLessThanOrEqual(1);
  }
}

/** Three quiet hourly checks after the run's real arm, dated as if armed four hours ago. */
async function scriptChecks(page: Page): Promise<{ newest: number }> {
  const armedAt = Math.floor(Date.now() / 1000 / HOUR) * HOUR - 4 * HOUR;
  const checks = [armedAt + HOUR, armedAt + 2 * HOUR, armedAt + 3 * HOUR];
  const quiet = { pair: SYMBOL, mode: "paper", entry_qty: "0", exit_qty: "0", stop_qty: "0", owned_qty_after: "0" };
  await page.route(
    (url) => url.pathname === "/api/v1/paper/ledger",
    async (route) => {
      if (route.request().method() !== "GET") {
        return route.fallback();
      }
      const response = await route.fetch();
      const body = (await response.json()) as { events?: LedgerEvent[] };
      const arm = (body.events ?? []).find((event) => event.kind === "arm" && event.pair === SYMBOL);
      if (arm === undefined) {
        return route.fulfill({ response });
      }
      const tick = (ts: number, detail: Record<string, unknown>): LedgerEvent => ({
        ts,
        kind: "tick",
        venue: arm.venue,
        pack: arm.pack,
        pair: SYMBOL,
        detail: { ...quiet, ...detail },
      });
      const events = [
        { ...arm, ts: armedAt },
        tick(checks[0], { reason: "warmup" }),
        tick(checks[1], { reason: "flat" }),
        tick(checks[2], { reason: "entry", entry_skipped: "insufficient_cash", cash_for_cap: "0", costmin: "0.5" }),
      ];
      return route.fulfill({ response, json: { ...body, events } });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/v1/paper/health",
    async (route) => {
      if (route.request().method() !== "GET") {
        return route.fallback();
      }
      const response = await route.fetch();
      const body = (await response.json()) as Record<string, unknown>;
      return route.fulfill({
        response,
        json: {
          ...body,
          state: "checked",
          last_check: checks[2],
          last_success: checks[2],
          scheduler_installed: true,
          scheduler_enabled: true,
        },
      });
    },
  );
  return { newest: checks[2] };
}

for (const viewport of VIEWPORTS) {
  test(`says the bot hasn't checked the market yet, from the engine's own ledger, at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);
    const writes = watchWrites(page);

    const panel = await openPanel(page);
    await expect(panel.getByTestId("run-guided-activity-empty")).toHaveText(EMPTY);
    await expect(panel.getByTestId("run-guided-activity-check")).toHaveCount(0);
    await expect(panel.getByRole("link")).toHaveCount(0);
    await expectPlaced(page, panel, viewport.desktop);
    await expectNoSidewaysScroll(page);
    await shot(page, `what-your-bot-did-empty-${viewport.slug}.png`);

    expect(writes.filter((write) => write.includes("/api/"))).toEqual([]);
  });

  test(`lists the run's checks newest first, with a reason only where one is recorded, at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);
    const { newest } = await scriptChecks(page);
    const writes = watchWrites(page);

    const panel = await openPanel(page);
    const rows = panel.getByTestId("run-guided-activity-check");
    await expect(rows).toHaveCount(3);
    await expect(rows.getByTestId("run-guided-activity-did")).toHaveText([
      "Checked: buy signal.",
      "Checked: no signal.",
      "Checked: indicators warming up.",
    ]);
    await expect(rows.nth(0).getByTestId("run-guided-activity-why")).toHaveText("Why no buy: insufficient cash.");
    await expect(rows.nth(1).getByTestId("run-guided-activity-why")).toHaveCount(0);
    await expect(rows.nth(2).getByTestId("run-guided-activity-why")).toHaveCount(0);
    await expect(rows.nth(0).locator("time")).toHaveAttribute("datetime", new Date(newest * 1000).toISOString());
    await expect(panel.getByTestId("run-guided-activity-empty")).toHaveCount(0);
    await expect(panel.getByTestId("run-guided-activity-missing")).toHaveCount(0);

    // The exact record waits in a closed Details.
    const details = rows.nth(0).getByTestId("run-guided-activity-details");
    await expect(details).not.toHaveAttribute("open", /.*/);
    await expect(rows.nth(0)).not.toContainText(SLUG, { useInnerText: true });
    await expectPlaced(page, panel, viewport.desktop);
    await expectNoSidewaysScroll(page);
    await shot(page, `what-your-bot-did-checks-${viewport.slug}.png`);

    await details.locator("summary").click();
    await expect(details).toContainText(`"pack": "${SLUG}"`);
    await expect(details).toContainText('"entry_skipped": "insufficient_cash"');
    await expectNoSidewaysScroll(page);
    await details.locator("summary").click();

    expect(writes.filter((write) => write.includes("/api/"))).toEqual([]);
  });
}
