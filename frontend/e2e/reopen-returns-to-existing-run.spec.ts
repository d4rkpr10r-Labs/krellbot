/**
 * Reopening the workstation returns to the existing paper run.
 *
 * A paper run is armed through the wizard, then:
 * - a fresh browser session (no cookies, no local storage) at 1440×900 and
 *   390×844 is told this browser is not connected and that strategies and
 *   paper runs are kept, with both routes back (quit Krellbot first and start
 *   it again, or paste a reconnect token) on screen without scrolling, and
 *   sees neither first-run setup nor a retry;
 * - Krellbot quit and started again on the same home opens a connected tab
 *   whose Home shows the existing run, never the wizard;
 * - the same browser, its first-run record kept but its session cookie gone,
 *   reloaded at the same address while Krellbot still runs: Home and
 *   Settings → This computer show the same notice, with both routes and no
 *   retry, at 1440×900 and 390×844;
 * - a reconnect token from Settings → This computer, pasted in the fresh
 *   browser, joins it to the same run;
 * - a wizard whose session is taken by another browser says to quit Krellbot
 *   and start it again, on screen at 390×844, instead of a retry that cannot
 *   work.
 * No browser without a session sends a command, nothing leaves loopback, and
 * the paper run is never armed a second time.
 */
import {
  chromium,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
} from "@playwright/test";
import { walkFirstRunWizardToWin } from "../journeys/helpers/journey-steps";
import {
  attachCommandLog,
  assertNoLiveOrderCommands,
  type CommandLog,
} from "./journey-harness/command-log";
import {
  expect,
  spawnGuardedPython,
  test,
  type JourneyScope,
} from "./journey-harness/journey-harness";
import {
  assertNoOffLoopback,
  attachNetworkGuard,
  type NetworkGuard,
} from "./journey-harness/network-guard";
import { sanitizedJourneyEnv } from "./journey-harness/spawn-layer";
import { spawnWorkstation } from "./workstation-harness";

test.use({ wizardColdOpen: "fresh" });

const WIZARD_KEY = "krellbot.home.firstRunWizard";
const NOT_CONNECTED = "This browser is not connected to Krellbot.";
const KEPT = "Krellbot is running at this address, and your strategies and paper runs are kept.";
const RELAUNCH_ROUTE =
  "Quit Krellbot first: press Ctrl+C in the window where it is running, or close that window. " +
  "Then start Krellbot again and use the page it opens or the address it prints.";
const RECONNECT_ROUTE =
  "Or, in a browser that is still connected, open Settings → This computer, choose Show reconnect code, and paste the token here.";
const SESSION_LOST = `This browser is no longer connected to Krellbot. ${RELAUNCH_ROUTE} Your strategies and paper runs are kept.`;

type FreshBrowser = {
  page: Page;
  context: BrowserContext;
  network: NetworkGuard;
  commands: CommandLog;
  requests: string[];
};

/** A browser session with no cookies and no local storage, under the journey guards. */
async function openFreshBrowser(
  browser: Browser,
  viewport: { width: number; height: number },
): Promise<FreshBrowser> {
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  // Records whether first-run setup ever attaches, even for a moment.
  await context.addInitScript(() => {
    const seen = window as unknown as { __kbWizardSeen?: boolean };
    seen.__kbWizardSeen = false;
    new MutationObserver(() => {
      if (document.querySelector('[data-testid="first-run-wizard"]') !== null) {
        seen.__kbWizardSeen = true;
      }
    }).observe(document, { childList: true, subtree: true });
  });
  const page = await context.newPage();
  const network = await attachNetworkGuard(page);
  const commands = await attachCommandLog(page);
  const requests: string[] = [];
  page.on("request", (request) => {
    requests.push(request.url());
  });
  return { page, context, network, commands, requests };
}

function assertFreshBrowserSentNoCommand(fresh: FreshBrowser, allowedWrites: string[]): void {
  assertNoOffLoopback(fresh.network);
  assertNoLiveOrderCommands(fresh.commands);
  const writes = fresh.commands.records.map((record) => new URL(record.url).pathname);
  expect(writes, "the fresh browser sends no command").not.toContain("/api/v1/commands");
  expect(writes, "the fresh browser writes only what joins its session").toEqual(allowedWrites);
}

async function wizardEverShown(page: Page): Promise<boolean> {
  return page.evaluate(
    () => (window as unknown as { __kbWizardSeen?: boolean }).__kbWizardSeen === true,
  );
}

async function launchFreshBrowser(journey: JourneyScope): Promise<Browser> {
  const env = Object.fromEntries(
    Object.entries(sanitizedJourneyEnv(journey.workstation.homeDir)).filter(
      (entry): entry is [string, string] => entry[1] !== undefined,
    ),
  );
  return chromium.launch({ headless: true, env });
}

/** Arm the paper run through the wizard and open the workspace on it. */
async function armThroughWizard(page: Page, baseURL: string): Promise<void> {
  await page.goto(baseURL);
  await walkFirstRunWizardToWin(page);
  await page.getByTestId("first-run-wizard-primary").click();
  await expect(page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1", {
    timeout: 20_000,
  });
  await expect(page.getByTestId("app-home-active-paper")).toContainText(
    /Dual moving average/i,
    { timeout: 15_000 },
  );
}

/** The server's armed fleet, read through a connected browser's session. */
async function fleet(page: Page): Promise<Array<{ pack_id: string; mode: string }>> {
  return page.evaluate(async () => {
    const response = await fetch("/api/v1/paper/fleet", { credentials: "include" });
    const body = (await response.json()) as {
      deployments?: Array<{ pack_id: string; mode: string }>;
    };
    return body.deployments ?? [];
  });
}

/** The notice a fresh browser gets: what is wrong, what is kept, both routes, nothing dead. */
async function expectNotConnectedNotice(page: Page, where: string): Promise<void> {
  const gate = page.getByTestId("session-gate");
  await expect(gate, `${where}: the gate says why`).toHaveAttribute("data-session-gate", "no_session", {
    timeout: 20_000,
  });
  const notice = page.getByTestId("local-session-notice");
  await expect(notice).toContainText(NOT_CONNECTED);
  await expect(notice).toContainText(KEPT);
  const relaunch = page.getByTestId("local-session-notice-relaunch");
  const reconnect = page.getByTestId("local-session-notice-reconnect");
  await expect(relaunch).toHaveText(RELAUNCH_ROUTE);
  await expect(reconnect).toHaveText(RECONNECT_ROUTE);
  for (const [name, route] of [
    ["the quit-and-start-again route", relaunch],
    ["the reconnect route", reconnect],
    ["the token field", page.getByTestId("app-home-reconnect-token-input")],
    ["Join with reconnect token", page.getByTestId("app-home-reconnect-redeem")],
  ] as const) {
    await expect(route, `${where}: ${name} is wholly on screen without scrolling`).toBeInViewport({
      ratio: 1,
    });
  }
  const scrolled = await page.evaluate(() => ({
    window: window.scrollY,
    gate: document.querySelector<HTMLElement>('[data-testid="session-gate"]')?.scrollTop ?? -1,
  }));
  expect(scrolled, `${where}: nothing has scrolled`).toEqual({ window: 0, gate: 0 });

  await expect(page.getByTestId("first-run-wizard")).toHaveCount(0);
  await expect(page.getByTestId("app-home-recover-session")).toHaveCount(0);
  await expect(page.getByText(/again to retry/i)).toHaveCount(0);
  await expect(page.getByText(/Recover the local session/i)).toHaveCount(0);
  await expect(page.getByText(/Start with a free paper strategy/i)).toHaveCount(0);
  expect(await wizardEverShown(page), `${where}: first-run setup never showed`).toBe(false);
}

test("a fresh browser is told it is not connected, and Krellbot quit and started again opens the existing run", async ({
  journey,
}) => {
  const baseURL = journey.workstation.baseURL;
  await armThroughWizard(journey.page, baseURL);
  expect(await fleet(journey.page)).toEqual([
    expect.objectContaining({ pack_id: "starter-dual-ma-crossover", mode: "paper" }),
  ]);

  const browser = await launchFreshBrowser(journey);
  let relaunched: Awaited<ReturnType<typeof spawnWorkstation>> | null = null;
  try {
    for (const viewport of [
      { width: 1440, height: 900 },
      { width: 390, height: 844 },
    ]) {
      const fresh = await openFreshBrowser(browser, viewport);
      await fresh.page.goto(baseURL);
      await expectNotConnectedNotice(fresh.page, `${viewport.width}×${viewport.height}`);
      assertFreshBrowserSentNoCommand(fresh, []);
      await fresh.context.close();
    }

    // Quit Krellbot first (Ctrl+C sends SIGINT), as the notice says, then
    // start it again the way it was started: same home, a new port.
    await journey.workstation.stop();
    const first = journey.workstation.child();
    if (first.exitCode === null && first.signalCode === null) {
      await new Promise<void>((done) => first.once("exit", () => done()));
    }
    relaunched = await spawnWorkstation(journey.workstation.homeDir, {
      port: 0,
      spawnProcess: (home, port, dist) =>
        spawnGuardedPython(
          ["-m", "krellbot", "workstation", "--port", String(port), "--dist", dist],
          { home, commandLog: journey.workstation.commandLog },
        ),
    });
    expect(relaunched.url).not.toBe(baseURL);

    const opened = await openFreshBrowser(browser, { width: 390, height: 844 });
    await opened.page.goto(relaunched.url);
    await expect(opened.page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1", {
      timeout: 20_000,
    });
    await expect(opened.page.getByTestId("app-home-active-paper")).toContainText(
      /Dual moving average/i,
      { timeout: 15_000 },
    );
    expect(await wizardEverShown(opened.page), "the started-again tab never showed first-run setup").toBe(
      false,
    );
    await expect(opened.page.getByTestId("first-win-celebrate")).toHaveCount(0);
    await expect(opened.page.getByTestId("workspace-setup-tour")).toHaveCount(0);
    expect(
      await opened.page.evaluate((key) => JSON.parse(window.localStorage.getItem(key) ?? "{}").status, WIZARD_KEY),
      "the started-again tab records first-run setup as done",
    ).toBe("completed");
    expect(await fleet(opened.page), "the run was never armed a second time").toEqual([
      expect.objectContaining({ pack_id: "starter-dual-ma-crossover", mode: "paper" }),
    ]);
    assertFreshBrowserSentNoCommand(opened, []);
    await opened.context.close();
  } finally {
    await browser.close();
    if (relaunched !== null) {
      const child = relaunched.child;
      const exited = new Promise<void>((done) => child.once("exit", () => done()));
      child.kill("SIGINT");
      await Promise.race([exited, new Promise((done) => setTimeout(done, 2_000))]);
      if (child.exitCode === null && child.signalCode === null) {
        child.kill("SIGKILL");
      }
    }
  }
});

/** The no-session notice inside `scope`: what is wrong, what is kept, both routes, no retry. */
async function expectNoSessionNoticeIn(page: Page, scope: Locator, where: string): Promise<void> {
  const notice = scope.getByTestId("local-session-notice");
  await expect(notice, `${where}: says why`).toHaveAttribute("data-session-problem", "no_session", {
    timeout: 20_000,
  });
  await expect(notice).toContainText(NOT_CONNECTED);
  await expect(notice).toContainText(KEPT);
  await expect(scope.getByTestId("local-session-notice-relaunch"), `${where}: names quitting first`).toHaveText(
    RELAUNCH_ROUTE,
  );
  await expect(scope.getByTestId("local-session-notice-reconnect"), `${where}: names the token`).toHaveText(
    RECONNECT_ROUTE,
  );
  await expect(scope.getByLabel("Reconnect token")).toBeVisible();
  await expect(scope.getByRole("button", { name: "Join with reconnect token" })).toBeVisible();
  await expect(page.getByTestId("app-home-recover-session"), `${where}: no retry`).toHaveCount(0);
  await expect(page.getByTestId("settings-recover-session"), `${where}: no retry`).toHaveCount(0);
  await expect(page.getByText(/Recover the local session/i)).toHaveCount(0);
  await expect(page.getByText(/again to retry/i)).toHaveCount(0);
}

test("the same browser without its session cookie gets the not-connected notice on Home and in Settings, with no retry", async ({
  journey,
}) => {
  const baseURL = journey.workstation.baseURL;
  const page = journey.page;
  await armThroughWizard(page, baseURL);
  expect(
    await page.evaluate((key) => JSON.parse(window.localStorage.getItem(key) ?? "{}").status, WIZARD_KEY),
    "this browser keeps first-run setup recorded as done",
  ).toBe("completed");
  const writesWithSession = journey.guards.commands.records.length;

  // The session cookie is gone; Krellbot still serves the same address.
  await page.context().clearCookies();
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ]) {
    const where = `${viewport.width}×${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto(baseURL);
    await expect(page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1", {
      timeout: 20_000,
    });
    await expectNoSessionNoticeIn(page, page.getByTestId("app-home-session-failure"), `${where} Home`);
    await expect(page.getByText(/Start with a free paper strategy/i)).toHaveCount(0);
    await expect(page.getByTestId("first-run-wizard")).toHaveCount(0);
    await expect(page.getByTestId("session-gate")).toHaveCount(0);

    await page.goto(`${baseURL}?view=settings&section=computer`);
    await expect(page.getByTestId("settings-section-computer")).toBeVisible({ timeout: 20_000 });
    await expectNoSessionNoticeIn(page, page.getByTestId("settings-session-failure"), `${where} Settings`);
  }

  expect(
    journey.guards.commands.records.slice(writesWithSession).map((record) => new URL(record.url).pathname),
    "nothing is written without a session",
  ).toEqual([]);
});

test("a reconnect token from Settings → This computer joins a fresh browser to the existing run", async ({
  journey,
}) => {
  const baseURL = journey.workstation.baseURL;
  const page = journey.page;
  await armThroughWizard(page, baseURL);

  await page.getByRole("button", { name: "Settings" }).click();
  await page.getByTestId("settings-nav-computer").click();
  await page.getByTestId("settings-reconnect-issue").click();
  const token = (await page.getByTestId("settings-reconnect-token").innerText()).trim();
  expect(token.length).toBeGreaterThan(0);

  const browser = await launchFreshBrowser(journey);
  try {
    const fresh = await openFreshBrowser(browser, { width: 390, height: 844 });
    await fresh.page.goto(baseURL);
    await expectNotConnectedNotice(fresh.page, "390×844 before the token");

    await fresh.page.getByLabel("Reconnect token").fill(token);
    await fresh.page.getByRole("button", { name: "Join with reconnect token" }).click();
    await expect(fresh.page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1", {
      timeout: 20_000,
    });
    await expect(fresh.page.getByTestId("app-home-active-paper")).toContainText(
      /Dual moving average/i,
      { timeout: 15_000 },
    );
    expect(await wizardEverShown(fresh.page), "the joined browser never showed first-run setup").toBe(
      false,
    );
    await expect(fresh.page.getByTestId("first-win-celebrate")).toHaveCount(0);
    expect(await fleet(fresh.page), "the run was never armed a second time").toEqual([
      expect.objectContaining({ pack_id: "starter-dual-ma-crossover", mode: "paper" }),
    ]);

    // The token went only into the redeem request's body.
    expect(fresh.page.url()).not.toContain(token);
    expect(fresh.requests.some((url) => url.includes(token))).toBe(false);
    const stored = await fresh.page.evaluate(() => JSON.stringify({ ...window.localStorage }));
    expect(stored).not.toContain(token);
    assertFreshBrowserSentNoCommand(fresh, ["/api/v1/session/reconnect/redeem"]);
    await fresh.context.close();
  } finally {
    await browser.close();
  }
});

test("a wizard whose session another browser took says to quit Krellbot and start it again, on screen at 390×844", async ({
  journey,
}) => {
  const baseURL = journey.workstation.baseURL;
  const page = journey.page;
  await page.setViewportSize({ width: 390, height: 844 });
  // This browser's own start never redeems, so the shell's token stays on offer.
  await page.route("**/api/v1/session/bootstrap", async (route) => {
    await route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"starting"}' });
  });
  await page.goto(baseURL);
  const wizard = page.getByTestId("first-run-wizard");
  await expect(wizard).toHaveAttribute("data-wizard-step", "welcome", { timeout: 20_000 });

  // Another browser opens the workstation and takes the one bootstrap token.
  const browser = await launchFreshBrowser(journey);
  try {
    const other = await openFreshBrowser(browser, { width: 1440, height: 900 });
    await other.page.goto(baseURL);
    await expect(other.page.getByTestId("first-run-wizard")).toHaveAttribute(
      "data-wizard-step",
      "welcome",
      { timeout: 20_000 },
    );
    await other.context.close();
  } finally {
    await browser.close();
  }

  await page.getByTestId("first-run-wizard-primary").click();
  await expect(wizard).toHaveAttribute("data-wizard-step", "choose");
  await page.getByTestId("first-run-wizard-use-starter-dual-ma-crossover").click();
  const alert = page.getByTestId("first-run-wizard-choose-error");
  await expect(alert).toHaveText(`Could not save that strategy: ${SESSION_LOST}`, { timeout: 20_000 });
  await expect(alert, "the message is wholly on screen without scrolling").toBeInViewport({ ratio: 1 });
  await expect(page.getByText(/again to retry/i)).toHaveCount(0);
  await expect(wizard).toHaveAttribute("data-wizard-step", "choose");
  const scrolled = await page.evaluate(() => ({
    window: window.scrollY,
    overlay: document.querySelector<HTMLElement>('[data-testid="first-run-wizard"]')?.scrollTop ?? -1,
  }));
  expect(scrolled, "nothing has scrolled").toEqual({ window: 0, overlay: 0 });
  const writes = journey.guards.commands.records.map((record) => new URL(record.url).pathname);
  expect(writes, "nothing was saved or armed").toEqual([]);
});
