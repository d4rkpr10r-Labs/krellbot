/**
 * The live section follows the release flag (M46.A3), rendered at 1440×900
 * and 390×844 against the real guarded workstation, which is a paper-only
 * release:
 * - Operations groups Promote to live candidate, Live authorization and the
 *   live preflight link in one collapsed section headed "Live trading is not
 *   in this build". It opens and closes from the keyboard and shows today's
 *   controls and reasons.
 * - Deploy groups its live preflight form and the live arm in one
 *   section of the same kind, after the panels that say why: what preflight
 *   is, the venue table and the guardrails stay in view.
 * - Before the engine's first release answer, and when that read fails, both
 *   screens keep the paper-only heading. After a reconnect, until the engine
 *   answers for the new session, both keep the controls grouped under a
 *   heading that claims neither posture.
 * Nothing on these pages sends anything but reads. The journey guards refuse
 * any live command and any request that leaves loopback. The seeded
 * deployment comes from `m3_seed.py`: a paper arm and two refusal records, no
 * orders.
 */
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import type { Locator, Page, Route } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

const HEADING = "Live trading is not in this build";
const UNCONFIRMED_HEADING = "Krellbot is checking whether this build has live trading";
const UNCONFIRMED_NOTE = "These controls stay here until Krellbot knows.";
const DEPLOY_CONTENTS = "The live preflight form and the live arm.";
/** The arm's own heading: "Kraken live arm" until M46.F17 renamed it "Live arm". */
const ARM_HEADING = /^(Kraken live arm|Live arm)$/;
const OPS_SUB_GROUPED =
  "Live status, entry freeze, and deployment controls first. Scheduler, notifications, and journal stay under Advanced.";
/** What Operations' Live status leads with while Krellbot is checking. */
const STATUS_CHECKING = "Live trading stays off until Krellbot confirms what this release allows.";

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

const PREFLIGHT_CONTROLS = [
  "live-preflight-account",
  "live-preflight-revision",
  "live-preflight-mode",
  "live-preflight-submit",
] as const;

const ARM_CONTROLS = [
  "live-arm-confirm-venue",
  "live-arm-confirm-revision",
  "live-arm-confirm-live",
  "live-arm-confirm-submit",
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

/** The engine never answers the release read while the test runs. */
async function holdReleaseReads(page: Page): Promise<() => number> {
  const held: Route[] = [];
  await page.route("**/api/v1/trust", (route) => {
    held.push(route);
  });
  return () => held.length;
}

/** The engine cannot answer the release read. */
async function refuseReleaseReads(page: Page): Promise<() => number> {
  let reads = 0;
  await page.route("**/api/v1/trust", async (route) => {
    reads += 1;
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "engine unavailable" }),
    });
  });
  return () => reads;
}

/**
 * The first session start reaches the engine, which starts the session, but
 * the page gets a 503: it offers "Recover the local session", and recovering
 * starts a new release session, as a reconnect does.
 */
async function failFirstSessionStart(page: Page): Promise<void> {
  let first = true;
  await page.route("**/api/v1/session/bootstrap", async (route) => {
    if (!first) {
      await route.fallback();
      return;
    }
    first = false;
    const started = await route.fetch({ maxRedirects: 0, maxRetries: 0 });
    expect(started.status()).toBe(200);
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "engine unavailable" }),
    });
  });
}

async function recoverSession(page: Page): Promise<void> {
  const recover = page.getByTestId("app-home-recover-session");
  await expect(recover).toBeVisible();
  await recover.click();
  await expect(page.getByTestId("app-home-session-failure")).toHaveCount(0);
}

async function expectSectionTitle(toggle: Locator, title: string, summary: string): Promise<void> {
  await expect(toggle.locator(".kbot-disclosure__title")).toHaveText(title);
  await expect(toggle.locator(".kbot-disclosure__lede")).toHaveText(summary);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
}

/** The paper entry freeze stays available outside the collapsed live controls. */
async function expectFreezeControls(page: Page): Promise<void> {
  await expect(page.locator(".kbot-ops__pagesub")).toHaveText(OPS_SUB_GROUPED);
  const freeze = page.getByTestId("ops-kill");
  await expect(freeze.getByRole("heading", { name: "Freeze new entries", exact: true })).toBeVisible();
  const engage = freeze.getByRole("button", { name: "Freeze new entries", exact: true });
  await expect(engage).toBeVisible();
  await expect(engage).toBeDisabled();
  await expect(freeze.getByRole("textbox", { name: "Reason", exact: true })).toHaveValue("");
  await expect(freeze.locator(".kbot-ops__kill-helper")).toHaveText(
    "Blocks arms, resumes and new exposure across spot, Kalshi and Polymarket. Strategy and protective exits, short covers, manual close, settlement, reconciliation, recording and research continue. Earlier fills stand.",
  );
}

/** Operations' live-only controls sit, collapsed, in the one section. */
async function expectOperationsGrouped(page: Page, title: string, summary: string, width: number): Promise<void> {
  await clickNav(page, "Operations");
  await expect(page.getByTestId("operations-view")).toBeVisible();
  const toggle = page.getByTestId("ops-live-section-toggle");
  const body = page.getByTestId("ops-live-section-body");
  await expectSectionTitle(toggle, title, summary);
  await expect(body).toBeHidden();
  await expect(body.getByTestId("ops-live-authorization")).toHaveCount(1);
  await expect(body.getByTestId("ops-open-deploy")).toHaveCount(1);
  await expect(page.getByTestId("ops-open-deploy")).toHaveCount(1);
  await expect(page.getByTestId("ops-live-authorization-panel")).toHaveCount(0);
  await expectFreezeControls(page);
  for (const id of LIVE_AUTH_CONTROLS) {
    await expect(page.getByTestId(id)).toBeDisabled();
  }
  await expectTouchTarget(toggle, width);
  await expectNoSidewaysScroll(page);
}

/**
 * Operations' Live status says what its section heading says: Krellbot is
 * checking. The engine is a paper-only build and Operations' own read says
 * so, but the release read has not answered since the reconnect, so the
 * status makes no paper-only claim.
 */
async function expectLiveStatusChecking(page: Page): Promise<void> {
  const status = page.getByTestId("ops-live-status");
  await expect(status).toContainText(STATUS_CHECKING);
  await expect(status).not.toContainText(/paper[- ]only/i);
}

/** Deploy's two live-only forms sit, collapsed, in the one section; the arm stays disabled. */
async function expectDeployGrouped(page: Page, title: string, summary: string, width: number): Promise<void> {
  await clickNav(page, "Deploy");
  await expect(page.getByTestId("live-preflight-panel")).toBeVisible();
  const toggle = page.getByTestId("deploy-live-section-toggle");
  const body = page.getByTestId("deploy-live-section-body");
  await expectSectionTitle(toggle, title, summary);
  await expect(body).toBeHidden();
  for (const id of [...PREFLIGHT_CONTROLS, ...ARM_CONTROLS]) {
    await expect(body.getByTestId(id)).toHaveCount(1);
    await expect(page.getByTestId(id)).toHaveCount(1);
  }
  for (const id of ARM_CONTROLS) {
    await expect(page.getByTestId(id)).toBeDisabled();
  }
  await expect(page.getByTestId("live-preflight-paper-only-venues")).toBeVisible();
  await expect(page.getByTestId("live-guardrails-panel")).toBeVisible();
  await expectTouchTarget(toggle, width);
  await expectNoSidewaysScroll(page);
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
    await expectFreezeControls(page);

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
    await expect(toggle).toBeFocused();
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
    await expect(toggle).toBeFocused();
    await expect(body).toBeHidden();
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`Deploy groups the live preflight form and the live arm in one collapsed section at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    const writes = recordWrites(page);
    await clickNav(page, "Deploy");

    // What preflight is, which venues can trade live, and the guardrails stay
    // in view, outside the section, which comes after them.
    const panel = page.getByTestId("live-preflight-panel");
    await expect(panel.getByRole("heading", { name: "Live preflight" })).toBeVisible();
    await expect(panel).toContainText("A preflight check cannot place an order or enable live trading.");
    await expect(page.getByTestId("live-preflight-paper-only-venues")).toBeVisible();
    await expect(page.getByTestId("live-preflight-venue-kraken")).toContainText(
      "stay off while this release is paper-only",
    );
    await expect(page.getByTestId("live-guardrails-ok")).toHaveText(
      "Not ready: live trading is off in this release.",
    );
    await expect(page.locator(".kbot-shell__pagesub")).toContainText(
      "Paper-only releases stay read-only and refuse live arming.",
    );
    expect(
      await page.evaluate(
        () =>
          document.querySelector('[data-testid="live-guardrails-panel"]')?.nextElementSibling?.getAttribute(
            "data-testid",
          ) ?? null,
      ),
    ).toBe("deploy-live-section");

    const toggle = page.getByTestId("deploy-live-section-toggle");
    const body = page.getByTestId("deploy-live-section-body");
    await expectSectionTitle(toggle, HEADING, DEPLOY_CONTENTS);
    await expect(page.getByTestId("deploy-live-section")).toHaveCount(1);
    await expect(body).toBeHidden();
    await expect(page.getByTestId("live-preflight-submit")).toBeHidden();
    await expect(page.getByTestId("live-arm-confirm-submit")).toBeHidden();
    await expectTouchTarget(toggle, viewport.width);
    await expectNoSidewaysScroll(page);

    // Enter opens it; focus stays on the toggle.
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(toggle).toBeFocused();
    await expect(body).toBeVisible();

    // The preflight form, as today: a dry run the person can fill in.
    await expect(body.getByTestId("live-preflight-form")).toBeVisible();
    for (const id of PREFLIGHT_CONTROLS) {
      await expect(body.getByTestId(id)).toBeVisible();
      await expectTouchTarget(page.getByTestId(id), viewport.width);
    }
    await expect(page.getByTestId("live-preflight-submit")).toBeEnabled();
    // The live arm, as today: every control disabled, with the engine's reason.
    const arm = body.getByTestId("live-arm-confirm-panel");
    await expect(arm.getByRole("heading", { name: ARM_HEADING })).toBeVisible();
    await expect(page.getByTestId("live-arm-confirm-paper-only")).toContainText(
      "Live arm is disabled in this paper-only release.",
    );
    for (const id of ARM_CONTROLS) {
      await expect(page.getByTestId(id)).toBeVisible();
      await expect(page.getByTestId(id)).toBeDisabled();
    }
    await expectNoSidewaysScroll(page);

    // The keyboard reaches the controls inside, in order, and skips the
    // disabled arm controls.
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("live-preflight-account")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("live-preflight-revision")).toBeFocused();
    await page.keyboard.type("synthetic-revision");
    await expect(page.getByTestId("live-preflight-revision")).toHaveValue("synthetic-revision");
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("live-preflight-mode")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("live-preflight-submit")).toBeFocused();
    await page.keyboard.press("Tab");
    const retry = page.getByTestId("live-arm-confirm-refresh");
    await expect(retry).toBeFocused();
    await expectTouchTarget(retry, viewport.width);
    for (const id of ARM_CONTROLS) {
      await expect(page.getByTestId(id)).not.toBeFocused();
    }

    // Space closes it; focus stays on the toggle.
    await toggle.focus();
    await page.keyboard.press("Space");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toBeFocused();
    await expect(body).toBeHidden();
    await expect(page.getByTestId("live-preflight-submit")).toBeHidden();
    await expect(page.getByTestId("live-arm-confirm-submit")).toBeHidden();
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`Operations and Deploy keep the paper-only heading while the first release read is on its way at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    const releaseReads = await holdReleaseReads(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    const writes = recordWrites(page);
    await expect.poll(releaseReads).toBeGreaterThan(0);

    await expectOperationsGrouped(page, HEADING, "Promote to live candidate, Live authorization and the link to Deploy.", viewport.width);
    await expectDeployGrouped(page, HEADING, DEPLOY_CONTENTS, viewport.width);
    await expect(page.getByText(UNCONFIRMED_HEADING)).toHaveCount(0);
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`Operations and Deploy keep the paper-only heading when the first release read fails at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    // The engine cannot answer the release read: the pages keep the
    // paper-only set this build ships, and say one thing throughout.
    const releaseReads = await refuseReleaseReads(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    const writes = recordWrites(page);
    await expect.poll(releaseReads).toBeGreaterThan(0);

    await expectOperationsGrouped(page, HEADING, "Promote to live candidate, Live authorization and the link to Deploy.", viewport.width);
    await expect(page.getByTestId("ops-live-status")).toContainText(
      "Live trading is disabled in this paper-only release.",
    );
    await expectDeployGrouped(page, HEADING, DEPLOY_CONTENTS, viewport.width);
    await expect(page.getByTestId("live-preflight-venue-kraken")).toContainText(
      "stay off while this release is paper-only",
    );
    await expect(page.locator(".kbot-shell__pagesub")).toContainText(
      "Paper-only releases stay read-only and refuse live arming.",
    );
    await expect(page.getByText(UNCONFIRMED_HEADING)).toHaveCount(0);
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`after a reconnect, Operations and Deploy claim neither posture while the release read is on its way at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await failFirstSessionStart(page);
    const releaseReads = await holdReleaseReads(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    const writes = recordWrites(page);
    await recoverSession(page);
    await expect.poll(releaseReads).toBeGreaterThan(0);

    const opsSummary = `Promote to live candidate, Live authorization and the link to Deploy. ${UNCONFIRMED_NOTE}`;
    await expectOperationsGrouped(page, UNCONFIRMED_HEADING, opsSummary, viewport.width);
    await expectLiveStatusChecking(page);
    await expectDeployGrouped(page, UNCONFIRMED_HEADING, `${DEPLOY_CONTENTS} ${UNCONFIRMED_NOTE}`, viewport.width);
    await expect(page.getByTestId("live-arm-confirm-unverified")).toHaveCount(1);
    await expect(page.getByTestId("live-preflight-venue-kraken")).not.toContainText("paper-only");
    expect(writes).toEqual([]);
    journey.assertGuards();
  });

  test(`after a reconnect, Operations and Deploy claim neither posture when the release read fails at ${viewport.name}`, async ({
    journey,
  }) => {
    const { page, workstation } = journey;
    await failFirstSessionStart(page);
    const releaseReads = await refuseReleaseReads(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    const writes = recordWrites(page);
    await recoverSession(page);
    await expect.poll(releaseReads).toBeGreaterThan(0);

    const opsSummary = `Promote to live candidate, Live authorization and the link to Deploy. ${UNCONFIRMED_NOTE}`;
    await expectOperationsGrouped(page, UNCONFIRMED_HEADING, opsSummary, viewport.width);
    await expectLiveStatusChecking(page);
    await expectDeployGrouped(page, UNCONFIRMED_HEADING, `${DEPLOY_CONTENTS} ${UNCONFIRMED_NOTE}`, viewport.width);
    await expect(page.getByTestId("live-arm-confirm-unverified")).toHaveCount(1);
    await expect(page.getByTestId("live-preflight-venue-kraken")).not.toContainText("paper-only");
    expect(writes).toEqual([]);
    journey.assertGuards();
  });
}
