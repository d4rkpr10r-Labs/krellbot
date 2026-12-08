/**
 * The live section follows the release flag (M46.A3), rendered at 1440×900
 * and 390×844 against the real guarded workstation, which is a paper-only
 * release:
 * - Operations groups Promote to live candidate, Live authorization and the
 *   live preflight link in one collapsed section headed "Live trading is not
 *   in this build". It opens and closes from the keyboard and shows today's
 *   controls and reasons.
 * - Deploy puts its live preflight form in the same kind of section. What
 *   preflight is, the venue table and the guardrails stay in view.
 * Opening and closing a section sends nothing. The journey guards refuse any
 * live command and any request that leaves loopback. The seeded deployment
 * comes from `m3_seed.py`: a paper arm and two refusal records, no orders.
 */
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import type { Locator, Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

const HEADING = "Live trading is not in this build";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

const LIVE_AUTH_CONTROLS = [
  "ops-live-auth-venue",
  "ops-live-auth-pair",
  "ops-live-auth-hours",
  "ops-live-auth-confirm",
  "ops-live-auth-grant",
  "ops-live-auth-revoke",
] as const;

/** Every request a page makes that is not a read. */
function recordWrites(page: Page): string[] {
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "GET" || request.method() === "HEAD") return;
    writes.push(`${request.method()} ${new URL(request.url()).pathname} ${request.postData() ?? ""}`);
  });
  return writes;
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function expectTouchTarget(control: Locator, width: number): Promise<void> {
  if (width > 640) return;
  const box = await control.boundingBox();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
}

for (const viewport of VIEWPORTS) {
  test(`Operations groups its live-only controls in one collapsed section at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    const seed = runGuardedCli(["frontend/e2e/m3_seed.py", workstation.homeDir], {
      home: workstation.homeDir,
      commandLog: workstation.commandLog,
    });
    expect(seed.status, seed.stdout + seed.stderr).toBe(0);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Operations");

    const card = page.getByTestId("ops-deployment-kraken-SUIUSD");
    await expect(card).toBeVisible();
    await expect(card.getByRole("button", { name: "Pause new buys" })).toBeVisible();
    await expect(card.getByRole("button", { name: "Promote to live candidate" })).toHaveCount(0);
    await expect(page.getByTestId("ops-live-status")).toContainText(
      "Live trading is disabled in this paper-only release.",
    );
    await expect(page.getByTestId("ops-live-authorization-panel")).toHaveCount(0);

    const toggle = page.getByTestId("ops-live-section-toggle");
    const body = page.getByTestId("ops-live-section-body");
    await expect(toggle.locator(".kbot-disclosure__title")).toHaveText(HEADING);
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(body).toBeHidden();
    await expectTouchTarget(toggle, viewport.width);
    await expectNoSidewaysScroll(page);

    const writes = recordWrites(page);
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(body).toBeVisible();

    const promote = page.getByTestId("ops-live-promote-kraken-SUIUSD");
    await expect(promote).toContainText("kraken · SUIUSD");
    const promoteButton = promote.getByRole("button", { name: "Promote to live candidate" });
    await expect(promoteButton).toBeVisible();
    await expectTouchTarget(promoteButton, viewport.width);
    await expect(body.getByTestId("ops-live-auth-paper-only")).toContainText(/paper-only/i);
    for (const id of LIVE_AUTH_CONTROLS) {
      await expect(page.getByTestId(id)).toBeDisabled();
    }
    await expect(body.getByRole("button", { name: "Deploy →" })).toBeVisible();
    await expectNoSidewaysScroll(page);

    await page.keyboard.press("Space");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(body).toBeHidden();
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`Deploy keeps the live preflight form in one collapsed section at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Deploy");

    const panel = page.getByTestId("live-preflight-panel");
    await expect(panel.getByRole("heading", { name: "Live preflight" })).toBeVisible();
    await expect(page.getByTestId("live-preflight-paper-only-venues")).toBeVisible();
    await expect(page.getByTestId("live-preflight-venue-kraken")).toContainText(
      "stay off while this release is paper-only",
    );
    await expect(page.getByTestId("live-guardrails-ok")).toHaveText(
      "Not ready: live trading is off in this release.",
    );

    const toggle = page.getByTestId("deploy-live-section-toggle");
    const submit = page.getByTestId("live-preflight-submit");
    await expect(toggle.locator(".kbot-disclosure__title")).toHaveText(HEADING);
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(submit).toBeHidden();
    await expectTouchTarget(toggle, viewport.width);
    await expectNoSidewaysScroll(page);

    const writes = recordWrites(page);
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("live-preflight-account")).toBeVisible();
    await expect(page.getByTestId("live-preflight-revision")).toBeVisible();
    await expect(page.getByTestId("live-preflight-mode")).toBeVisible();
    await expect(submit).toBeVisible();
    await expect(submit).toBeEnabled();
    await expectTouchTarget(submit, viewport.width);
    await expectNoSidewaysScroll(page);

    await page.keyboard.press("Space");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(submit).toBeHidden();
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`Deploy keeps the paper-only heading when the release read fails at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    // The engine cannot answer the release read: the page keeps the
    // paper-only set this build ships, and says one thing throughout.
    let trustReads = 0;
    await page.route("**/api/v1/trust", async (route) => {
      trustReads += 1;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: "engine unavailable" }),
      });
    });
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Deploy");
    await expect.poll(() => trustReads).toBeGreaterThan(0);

    const toggle = page.getByTestId("deploy-live-section-toggle");
    await expect(toggle.locator(".kbot-disclosure__title")).toHaveText(HEADING);
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByTestId("live-preflight-submit")).toBeHidden();
    await expect(page.getByTestId("live-preflight-venue-kraken")).toContainText(
      "stay off while this release is paper-only",
    );
    await expect(page.locator(".kbot-shell__pagesub")).toContainText(
      "Paper-only releases stay read-only and refuse live arming.",
    );
    await expect(page.getByText("Krellbot is checking whether this build has live trading")).toHaveCount(0);
    await expectNoSidewaysScroll(page);
    journey.assertGuards();
  });
}
