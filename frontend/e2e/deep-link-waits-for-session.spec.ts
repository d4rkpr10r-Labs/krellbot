/**
 * A deep link on a fresh load waits for the session.
 *
 * `/?view=krell` and `/?view=deployments` mount their view on the first
 * render, while the page is still redeeming its one-time bootstrap token.
 * Their first reads wait for that session: they are answered, and no
 * "session required" or 403 message shows at any point, without the person
 * doing anything. A session the engine refuses, or a start it never answers,
 * still ends in an error the person can see once the page's wait is over,
 * never in a view that keeps loading. The views never ask for a session of
 * their own: starting or recovering it stays with the page and the shell.
 *
 * Real guarded workstation (journey harness): a fresh home, a fresh browser
 * profile, the real engine's routes, nothing leaves loopback. The engine's
 * answer to the bootstrap is held until the deep-linked view has mounted
 * and painted, so the race a slow start loses happens on every run.
 * Contract: KRELL-SIGNAL-20261010.
 */
import type { Page } from "@playwright/test";
import { clickNav, expandDisclosure } from "../journeys/helpers/journey-steps";
import { test, expect } from "./journey-harness/journey-harness";

const BOOTSTRAP_PATH = "/api/v1/session/bootstrap";
const CSRF_PATH = "/api/v1/session/csrf";

/** A read sent before the session showed these (Krell, then Deploy's two panels). */
const REFUSAL_TEXT = /session required|\(http_403\)|failed: 403/i;

/**
 * A start that ends without a session, or never ends: a deep-linked view's
 * reads wait until the page is 10 s old (`SESSION_WAIT_DEADLINE_MS`), then go
 * out and show the engine's refusal. Generous for a loaded runner.
 */
const WAIT_ENDS_TIMEOUT_MS = 40_000;

type DeepLink = {
  name: string;
  view: string;
  /** The nav item that opens the view. */
  nav: string;
  /** Mounted from the URL on the first render, before the session is up. */
  root: string;
  /** The view's first reads (GET paths). */
  reads: string[];
  /** Resolves once the view shows what its first reads answered. */
  loaded(page: Page): Promise<void>;
  /** Resolves once the view shows its own error for a refused first read (`timeout` for that error). */
  refusedShown(page: Page, timeout?: number): Promise<void>;
  /** The view's own way to read again after a refusal, as a person uses it. */
  retry(page: Page): Promise<void>;
};

const DEEP_LINKS: DeepLink[] = [
  {
    name: "Krell",
    view: "krell",
    nav: "Krell",
    root: "krell-view",
    reads: ["/api/v1/krell/conversation"],
    async loaded(page) {
      const view = page.getByTestId("krell-view");
      await expect(view.getByTestId("krell-welcome")).toBeVisible();
      await expect(view.getByText("Loading Krell…")).toHaveCount(0);
      await expect(view.getByRole("alert")).toHaveCount(0);
    },
    async refusedShown(page, timeout) {
      const view = page.getByTestId("krell-view");
      await expect(view.getByRole("alert")).toBeVisible({ timeout });
      await expect(view.getByRole("button", { name: "Try again", exact: true })).toBeVisible();
      await expect(view.getByText("Loading Krell…")).toHaveCount(0);
    },
    async retry(page) {
      await page.getByTestId("krell-view").getByRole("button", { name: "Try again", exact: true }).click();
    },
  },
  {
    name: "Deploy",
    view: "deployments",
    nav: "Deploy",
    root: "live-guardrails-panel",
    reads: ["/api/v1/operations/live-guardrails", "/api/v1/operations/live-authorization"],
    async loaded(page) {
      await expect(page.getByTestId("live-guardrails-result")).toBeVisible();
      await expect(page.getByTestId("live-guardrails-refresh")).toHaveText("Refresh");
      await expect(page.getByTestId("live-guardrails-load-error")).toHaveCount(0);
      // The live arm sits, mounted, in the collapsed live section.
      await expect(page.getByTestId("live-arm-confirm-refresh")).toHaveText("Retry");
      await expect(page.getByTestId("live-arm-confirm-load-error")).toHaveCount(0);
    },
    async refusedShown(page, timeout) {
      await expect(page.getByTestId("live-guardrails-load-error")).toBeVisible({ timeout });
      await expect(page.getByTestId("live-guardrails-refresh")).toHaveText("Refresh");
      await expect(page.getByTestId("live-arm-confirm-load-error")).toHaveCount(1);
      await expect(page.getByTestId("live-arm-confirm-refresh")).toHaveText("Retry");
    },
    async retry(page) {
      await page.getByTestId("live-guardrails-refresh").click();
      // The live arm's Retry sits in the collapsed live section.
      await expandDisclosure(page, "deploy-live-section");
      await page.getByTestId("live-arm-confirm-refresh").click();
    },
  },
];

type Seen = { text: string[] };

/** Records every refusal message the page ever shows, however briefly. */
async function watchForRefusalText(page: Page): Promise<void> {
  await page.addInitScript((source) => {
    const pattern = new RegExp(source, "i");
    const seen: string[] = [];
    (window as unknown as { __krellbotRefusalText: Seen }).__krellbotRefusalText = { text: seen };
    const check = (): void => {
      const text = document.body?.textContent ?? "";
      const match = pattern.exec(text);
      if (match === null) return;
      const around = text.slice(Math.max(0, match.index - 60), match.index + match[0].length + 20);
      if (!seen.includes(around)) seen.push(around);
    };
    new MutationObserver(check).observe(document, { subtree: true, childList: true, characterData: true });
  }, REFUSAL_TEXT.source);
}

async function refusalTextSeen(page: Page): Promise<string[]> {
  return page.evaluate(
    () => (window as unknown as { __krellbotRefusalText?: Seen }).__krellbotRefusalText?.text ?? ["(watcher missing)"],
  );
}

/** Two frames: the mounted view has run its effects and painted. */
async function twoFrames(page: Page): Promise<void> {
  await page.evaluate(
    () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
  );
}

function deepLinkUrl(baseURL: string, view: string): string {
  return `${baseURL.replace(/\/$/, "")}/?view=${view}`;
}

for (const link of DEEP_LINKS) {
  test(`${link.name} opened by deep link on a fresh load reads only once the session is ready`, async ({
    journey,
  }) => {
    const page = journey.page;
    await watchForRefusalText(page);

    // Every API refusal for lack of a session, from any part of the page.
    const refused: string[] = [];
    page.on("response", (response) => {
      const url = new URL(response.url());
      if (url.pathname.startsWith("/api/") && response.status() === 403) {
        refused.push(`${response.request().method()} ${url.pathname}`);
      }
    });
    // First reads sent while the engine's bootstrap answer is still held, and
    // any existing-session CSRF read (the views add no session request here).
    let sessionHeld = true;
    const early: string[] = [];
    const csrfReads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (sessionHeld && link.reads.includes(path)) early.push(path);
      if (path === CSRF_PATH) csrfReads.push(`${request.method()} ${path}`);
    });

    let bootstrapArrived!: () => void;
    const arrived = new Promise<void>((resolve) => {
      bootstrapArrived = resolve;
    });
    let releaseBootstrap!: () => void;
    const held = new Promise<void>((resolve) => {
      releaseBootstrap = resolve;
    });
    let bootstrapRequests = 0;
    await page.route(`**${BOOTSTRAP_PATH}`, async (route) => {
      bootstrapRequests += 1;
      bootstrapArrived();
      await held;
      await route.fallback();
    });
    const answers = link.reads.map((path) =>
      page.waitForResponse(
        (response) => new URL(response.url()).pathname === path && response.request().method() === "GET",
        { timeout: 30_000 },
      ),
    );

    await page.goto(deepLinkUrl(journey.workstation.baseURL, link.view));
    await arrived;
    await expect(page.getByTestId(link.root)).toBeVisible();
    await twoFrames(page);
    sessionHeld = false;
    releaseBootstrap();

    const responses = await Promise.all(answers);
    expect(early, "first reads sent before the session was ready").toEqual([]);
    for (const response of responses) {
      expect(response.status(), new URL(response.url()).pathname).toBe(200);
    }
    await link.loaded(page);
    expect(refused, "API reads refused for lack of a session").toEqual([]);
    expect(await refusalTextSeen(page), "refusal messages shown").toEqual([]);
    // One redeem, the page's own, shared by the shell and the view.
    expect(bootstrapRequests, "bootstrap redeems").toBe(1);
    expect(csrfReads, "existing-session CSRF reads").toEqual([]);
    await expect(page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1");
    journey.assertGuards();
  });

  test(`${link.name} opened by deep link still shows an error when the engine refuses the session`, async ({
    journey,
  }) => {
    const page = journey.page;
    // The engine itself refuses: the bootstrap carries a token it never issued.
    await page.route(`**${BOOTSTRAP_PATH}`, async (route) => {
      await route.fallback({ postData: JSON.stringify({ token: "not-the-issued-token" }) });
    });
    const bootstrap = page.waitForResponse((response) => new URL(response.url()).pathname === BOOTSTRAP_PATH);

    await page.goto(deepLinkUrl(journey.workstation.baseURL, link.view));
    expect((await bootstrap).ok(), "the engine refused the bootstrap").toBe(false);
    await link.refusedShown(page, WAIT_ENDS_TIMEOUT_MS);
    journey.assertGuards();
  });

  test(`${link.name} opened by deep link after a failed session start sends no session request of its own`, async ({
    journey,
  }) => {
    const page = journey.page;
    const baseURL = journey.workstation.baseURL.replace(/\/$/, "");
    // The page keeps its CSRF token in module memory, out of a browser test's
    // reach. What the test can see is every request the page sends: none may
    // be a session request beyond the page's own start, so none could have
    // read a token in, and the shell's account of the session stays true.
    const sessionRequests: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      const shellRead = url.pathname === "/" && request.resourceType() !== "document";
      if (url.pathname.startsWith("/api/v1/session/") || shellRead) {
        sessionRequests.push(`${request.method()} ${url.pathname}`);
      }
    });
    // The page's own start fails: its bootstrap carries a token the engine
    // never issued, so the engine refuses it and the issued token stays unused.
    await page.route(`**${BOOTSTRAP_PATH}`, async (route) => {
      await route.fallback({ postData: JSON.stringify({ token: "not-the-issued-token" }) });
    });

    await page.goto(deepLinkUrl(baseURL, link.view));
    await link.refusedShown(page, WAIT_ENDS_TIMEOUT_MS);
    // Workspace says the session failed, and how to recover it.
    await clickNav(page, "Workspace");
    const failure = page.getByTestId("app-home-session-failure");
    await expect(failure).toBeVisible();
    const reported = await failure.innerText();
    await clickNav(page, link.nav);
    await link.refusedShown(page);

    // Another tab redeems the issued token. The browser now holds a session
    // cookie, while this page's start stays failed.
    const otherTab = await page.context().newPage();
    await otherTab.goto(baseURL);
    await expect(otherTab.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "1");
    await expect(otherTab.getByTestId("app-home-session-failure")).toHaveCount(0);
    await otherTab.close();
    // Asked from outside the page: the engine would answer this page's CSRF
    // read with that session's token.
    const csrf = await page.context().request.get(`${baseURL}${CSRF_PATH}`);
    expect(csrf.status(), "a CSRF read with the browser's cookie").toBe(200);
    expect(((await csrf.json()) as { csrf_token?: unknown }).csrf_token).toEqual(expect.any(String));

    // The view's own retry: its reads carry the browser's cookie and are answered.
    await link.retry(page);
    await link.loaded(page);

    // Workspace still says the session failed, the same way.
    await clickNav(page, "Workspace");
    await expect(failure).toBeVisible();
    expect(await failure.innerText()).toBe(reported);
    expect(sessionRequests, "session requests from the page").toEqual([`POST ${BOOTSTRAP_PATH}`]);
    journey.assertGuards();
  });

  test(`${link.name} opened by deep link still shows an error when the engine never answers the session start`, async ({
    journey,
  }) => {
    const page = journey.page;
    // The bootstrap is held for the whole test: the page's start never ends.
    let bootstrapSent = false;
    let releaseBootstrap!: () => void;
    const held = new Promise<void>((resolve) => {
      releaseBootstrap = resolve;
    });
    await page.route(`**${BOOTSTRAP_PATH}`, async (route) => {
      bootstrapSent = true;
      await held;
      await route.abort().catch(() => undefined);
    });
    try {
      await page.goto(deepLinkUrl(journey.workstation.baseURL, link.view));
      await link.refusedShown(page, WAIT_ENDS_TIMEOUT_MS);
      expect(bootstrapSent, "the page asked for its session").toBe(true);
      // Still unanswered: the view stopped waiting on its own.
      await expect(page.getByTestId("kbot-shell")).toHaveAttribute("data-bootstrap-done", "0");
    } finally {
      releaseBootstrap();
    }
    journey.assertGuards();
  });
}
