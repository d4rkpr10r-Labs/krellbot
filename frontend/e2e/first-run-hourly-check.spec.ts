/**
 * M41.12: Start's hourly check, and when the next market check is.
 *
 * A wizard walk with the box ticked (the default) turns the hourly check on
 * through the journey harness's scheduler fake: the read, install and enable
 * are answered in the browser and none reaches the guarded workstation, so
 * no real scheduler is installed. The scenario fails if one does: the
 * harness refuses unfaked scheduler requests, the Python guard refuses
 * systemctl / launchctl / schtasks, and unit files under the home fail it.
 *
 * Paper health comes from the real engine, which has no scheduler here. The
 * spec adds to each read what the engine says once one is installed and
 * enabled: installed, enabled, and the next :01 slot as `next_check_at`
 * (pinned in tests/test_paper_health_next_check.py). Each changed screen is
 * rendered at 1440×900 and 390×844 and attached as a screenshot.
 *
 * A failed install is said, never hidden: one that installs nothing, and
 * one that installs the check but not its missed-check alerts (the engine's
 * `heartbeat_install_failed`), which the enable that follows clears from the
 * engine's record. KRELL-SIGNAL-20261010.
 */
import type { Locator, Page, TestInfo } from "@playwright/test";
import { expect, test } from "./journey-harness/journey-harness";
import { schedulerUnitFiles, type SchedulerFakeState } from "./journey-harness/scheduler-fake";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const DESKTOP = { width: 1440, height: 900 } as const;
const PHONE = { width: 390, height: 844 } as const;
const LABEL =
  "Check the market every hour while this computer is on (adds a background task to this computer)";
const WAITING = "Waiting for the first market check.";
const NEXT_CHECK = /Next market check around \d{1,2}:\d{2}\s(AM|PM)\./;

/** The next :01 slot after now, in unix seconds, on whole UTC hours (the engine uses local hours). */
function nextSlot(): number {
  const now = Math.floor(Date.now() / 1000);
  const slot = Math.floor(now / 3600) * 3600 + 60;
  return slot > now ? slot : slot + 3600;
}

/** Paper health reads say what the engine says for the scheduler `state` describes. */
async function healthFollowsScheduler(page: Page, state: SchedulerFakeState): Promise<void> {
  await page.route(
    (url) => url.pathname === "/api/v1/paper/health",
    async (route) => {
      const response = await route.fetch();
      const body = (await response.json()) as Record<string, unknown>;
      if (body.armed === true) {
        const on = state.installed && state.enabled;
        Object.assign(body, {
          scheduler_installed: state.installed,
          scheduler_enabled: state.enabled,
          next_check_at: on ? nextSlot() : null,
        });
      }
      await route.fulfill({ response, json: body });
    },
  );
}

async function walkToStart(page: Page, baseURL: string): Promise<Locator> {
  await page.setViewportSize(DESKTOP);
  await page.goto(baseURL);
  const wizard = page.getByTestId("first-run-wizard");
  await expect(wizard).toHaveAttribute("data-wizard-step", "welcome");
  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "choose");
  await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "start_paper", { timeout: 20_000 });
  return wizard;
}

/** Show `target` at both sizes: on screen, no sideways scroll, a screenshot each. */
async function renderAtBothSizes(page: Page, testInfo: TestInfo, name: string, target: Locator): Promise<void> {
  for (const viewport of [DESKTOP, PHONE]) {
    await page.setViewportSize(viewport);
    await target.scrollIntoViewIfNeeded();
    await expect(target).toBeVisible();
    const box = await target.boundingBox();
    expect(box, name).not.toBeNull();
    expect(box!.x, `${name} at ${viewport.width}`).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width, `${name} at ${viewport.width}`).toBeLessThanOrEqual(viewport.width);
    const sideways = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(sideways, `${name} scrolls sideways at ${viewport.width}`).toBeLessThanOrEqual(1);
    const shot = testInfo.outputPath(`${name}-${viewport.width}x${viewport.height}.png`);
    await page.screenshot({ path: shot });
    await testInfo.attach(`${name}-${viewport.width}x${viewport.height}`, { path: shot, contentType: "image/png" });
  }
  await page.setViewportSize(DESKTOP);
}

test("Start's hourly check is on by default, turns on through the harness fake without reaching the real scheduler, and the next check time shows on the status step, Home and Guided Run", async ({
  journey,
}, testInfo) => {
  const page = journey.page;
  const scheduler = journey.guards.scheduler;
  await healthFollowsScheduler(page, scheduler.state);
  const wizard = await walkToStart(page, journey.workstation.baseURL);

  const hourly = page.getByTestId("first-run-wizard-hourly-check");
  await expect(hourly).toHaveText(LABEL);
  await expect(page.getByTestId("first-run-wizard-hourly-check-box")).toBeChecked();
  expect((await hourly.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await renderAtBothSizes(page, testInfo, "wizard-start-hourly-check", hourly);
  expect(scheduler.calls).toEqual([]);

  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "status", { timeout: 20_000 });
  expect(scheduler.calls).toEqual([
    { method: "GET", path: "/api/v1/scheduler" },
    { method: "POST", path: "/api/v1/scheduler/install" },
    { method: "POST", path: "/api/v1/scheduler/enable" },
  ]);
  expect(scheduler.state).toEqual({ installed: true, enabled: true, last_error: null });
  expect(scheduler.refused).toEqual([]);
  expect(schedulerUnitFiles(journey.workstation.homeDir)).toEqual([]);
  expect(journey.workstation.commandLog.schedulerRefusals()).toEqual([]);

  const sentence = page.getByTestId("first-run-wizard-sentence");
  await expect(sentence).toContainText(WAITING);
  await expect(sentence).toContainText(NEXT_CHECK);
  await expect(page.getByTestId("paper-nothing-checks-run")).toHaveCount(0);
  await expect(page.getByTestId("first-run-wizard-hourly-check-failed")).toHaveCount(0);
  await renderAtBothSizes(page, testInfo, "wizard-status-next-check", sentence);

  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "win");
  await page.getByTestId("first-run-wizard-primary").click();
  await journey.waitForSessionReady(page);

  const homeRun = page.getByTestId("app-home-active-paper");
  await expect(homeRun).toContainText(WAITING, { timeout: 20_000 });
  await expect(homeRun).toContainText(NEXT_CHECK);
  await renderAtBothSizes(page, testInfo, "home-next-check", homeRun);

  await clickNav(page, "Run");
  const lastCheck = page.getByTestId("run-guided-running").getByTestId("run-guided-watch-last-check");
  await expect(lastCheck).toContainText(NEXT_CHECK, { timeout: 20_000 });
  await renderAtBothSizes(page, testInfo, "guided-run-next-check", lastCheck);

  expect(scheduler.calls).toHaveLength(3);
  journey.assertGuards();
});

test("A failed hourly-check install is said plainly on the status step, and the nothing-checks note stays", async ({
  journey,
}, testInfo) => {
  const page = journey.page;
  const scheduler = journey.guards.scheduler;
  await healthFollowsScheduler(page, scheduler.state);
  // This spec's own answer for install runs ahead of the harness fake.
  await page.route(
    (url) => url.pathname === "/api/v1/scheduler/install",
    (route) =>
      route.fulfill({
        json: { schema_version: "1", installed: false, enabled: false, last_error: "owner_conflict" },
      }),
  );
  const wizard = await walkToStart(page, journey.workstation.baseURL);
  await expect(page.getByTestId("first-run-wizard-hourly-check-box")).toBeChecked();

  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "status", { timeout: 20_000 });
  expect(scheduler.calls).toEqual([{ method: "GET", path: "/api/v1/scheduler" }]);
  expect(scheduler.state).toEqual({ installed: false, enabled: false, last_error: null });

  const failed = page.getByTestId("first-run-wizard-hourly-check-failed");
  await expect(failed).toHaveText(
    "The hourly check couldn't be turned on: this Krellbot folder still records an earlier install, so a new background task wasn't added (owner_conflict).",
  );
  await expect(page.getByTestId("paper-nothing-checks-run")).toContainText(
    "Nothing checks this run automatically yet.",
  );
  const sentence = page.getByTestId("first-run-wizard-sentence");
  await expect(sentence).toContainText("Armed on paper, not checking automatically.");
  await expect(sentence).not.toContainText(NEXT_CHECK);
  await renderAtBothSizes(page, testInfo, "wizard-status-hourly-check-failed", failed);

  expect(schedulerUnitFiles(journey.workstation.homeDir)).toEqual([]);
  journey.assertGuards();
});

test("An install that couldn't set up missed-check alerts is said with its code on the status step, beside the next check time", async ({
  journey,
}, testInfo) => {
  const page = journey.page;
  const scheduler = journey.guards.scheduler;
  await healthFollowsScheduler(page, scheduler.state);
  // The engine wrote the tick's units but not the heartbeat's, so it answers
  // installed with the error. This spec's answer runs ahead of the harness
  // fake, whose enable then turns the check on and clears the error, as the
  // engine's does.
  await page.route(
    (url) => url.pathname === "/api/v1/scheduler/install",
    (route) => {
      Object.assign(scheduler.state, { installed: true, enabled: false, last_error: "heartbeat_install_failed" });
      return route.fulfill({ json: { schema_version: "1", ...scheduler.state } });
    },
  );
  const wizard = await walkToStart(page, journey.workstation.baseURL);
  await expect(page.getByTestId("first-run-wizard-hourly-check-box")).toBeChecked();

  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "status", { timeout: 20_000 });
  expect(scheduler.calls).toEqual([
    { method: "GET", path: "/api/v1/scheduler" },
    { method: "POST", path: "/api/v1/scheduler/enable" },
  ]);
  expect(scheduler.state).toEqual({ installed: true, enabled: true, last_error: null });

  const sentence = page.getByTestId("first-run-wizard-sentence");
  await expect(sentence).toContainText(WAITING);
  await expect(sentence).toContainText(NEXT_CHECK);
  const alerts = page.getByTestId("first-run-wizard-hourly-check-install-error");
  await expect(alerts).toHaveText(
    "The hourly check is on, but missed-check alerts couldn't be set up (heartbeat_install_failed).",
  );
  await expect(page.getByTestId("first-run-wizard-hourly-check-failed")).toHaveCount(0);
  await expect(page.getByTestId("paper-nothing-checks-run")).toHaveCount(0);
  await renderAtBothSizes(page, testInfo, "wizard-status-missed-check-alerts-not-set-up", alerts);

  expect(schedulerUnitFiles(journey.workstation.homeDir)).toEqual([]);
  journey.assertGuards();
});
