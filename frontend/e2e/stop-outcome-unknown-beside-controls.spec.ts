/**
 * A slow or lost reply to the run's controls, in Chromium against the real
 * guarded workstation (Run → Advanced → Paper status). The outcome is said
 * right under the "Control the run" buttons, inside the viewport with Refresh
 * status just after the press, at 390×844 and 1440×900; a person who
 * scrolled away meanwhile is left where they scrolled. A lost reply to Stop
 * says "outcome unknown" at once; a held reply to Pause says it within about
 * 10 seconds. Refresh status reads meanwhile, the command request is made
 * exactly once, and once the held reply is let through the panel shows the
 * engine's real state. Keyboard focus is never left on the page itself.
 *
 * Fresh synthetic home and loopback workstation per test; the run is the
 * first-run wizard's paper run. Nothing leaves the machine.
 */
import type { Locator, Page, Request } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import {
  chooseAdvancedRunMode,
  clickNav,
  walkFirstRunWizardToWin,
} from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const VIEWPORTS = [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
] as const;

const BOUND_MS = 10_000;

async function openRunWithPaperRunGoing(
  journey: {
    page: Page;
    workstation: { baseURL: string };
    waitForSessionReady: (page: Page) => Promise<void>;
  },
  viewport: { width: number; height: number },
): Promise<Page> {
  const page = journey.page;
  await chooseAdvancedRunMode(page);
  await page.setViewportSize(viewport);
  await page.goto(journey.workstation.baseURL);
  await walkFirstRunWizardToWin(page);
  await page.getByTestId("first-run-wizard-primary").click();
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await expect(page.getByRole("button", { name: "Stop paper run", exact: true })).toBeVisible({
    timeout: 20_000,
  });
  await waitForControlsToSettle(page);
  return page;
}

/**
 * The Run page's panels arrive in turns, and those above Paper status push it
 * down for a moment after Stop is first shown. Press only once the controls
 * have stopped moving, as a person would: the check is what the panel does
 * after the press, not where the page's loading leaves it.
 */
async function waitForControlsToSettle(page: Page): Promise<void> {
  const controls = page.getByTestId("paper-run-controls");
  let last = "";
  await expect
    .poll(
      async () => {
        const now = await controls.evaluate(
          (node) =>
            `${Math.round(node.getBoundingClientRect().top + window.scrollY)}:` +
            `${document.documentElement.scrollHeight}`,
        );
        const steady = now === last;
        last = now;
        return steady;
      },
      { intervals: [500], timeout: 15_000 },
    )
    .toBe(true);
}

/** The paper commands the page sends, by name, in order. */
function recordCommands(page: Page): string[] {
  const sent: string[] = [];
  page.on("request", (request: Request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/commands") {
      const body = request.postDataJSON() as { command?: unknown } | null;
      sent.push(typeof body?.command === "string" ? body.command : "?");
    }
  });
  return sent;
}

/**
 * The page scrolls in whole pixels, so an element the panel brings into view
 * by the least distance can end a fraction of a pixel past the viewport's
 * edge (Refresh status at 390×844 ends at 844.27). Measured in whole pixels,
 * that fraction is not counted as out of view.
 */
const WHOLE_PIXELS = { wholePixels: true } as const;

type Box = { x: number; y: number; width: number; height: number };

/** ``box`` shrunk to the whole pixels it covers. */
function wholePixelsOf(box: Box): Box {
  const x = Math.ceil(box.x);
  const y = Math.ceil(box.y);
  return { x, y, width: Math.floor(box.x + box.width) - x, height: Math.floor(box.y + box.height) - y };
}

/** On screen, uncovered, with no scrolling needed to see it. */
async function expectInViewport(
  page: Page,
  target: Locator,
  { wholePixels = false }: { wholePixels?: boolean } = {},
): Promise<void> {
  const size = page.viewportSize();
  const measured = await target.boundingBox();
  expect(size).not.toBeNull();
  expect(measured).not.toBeNull();
  const box = wholePixels && measured !== null ? wholePixelsOf(measured) : measured;
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(size!.width);
  expect(box!.y + box!.height).toBeLessThanOrEqual(size!.height);
  // Not under the sticky brand bar or anything else.
  expect(
    await target.evaluate((node) => {
      const rect = node.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
      return hit !== null && node.contains(hit);
    }),
  ).toBe(true);
}

/** Whether any part of ``target`` is inside the viewport. */
async function inView(page: Page, target: Locator): Promise<boolean> {
  const size = page.viewportSize();
  const box = await target.boundingBox();
  return box !== null && size !== null && box.y + box.height > 0 && box.y < size.height;
}

/** Wait until ``target`` has stopped moving on screen: the page has finished scrolling. */
async function waitForScrollToSettle(page: Page, target: Locator): Promise<void> {
  let last = "";
  await expect
    .poll(
      async () => {
        const box = await target.boundingBox();
        const now = `${box?.y ?? "none"}`;
        const steady = now === last;
        last = now;
        return steady;
      },
      { intervals: [250], timeout: 10_000 },
    )
    .toBe(true);
}

/**
 * Scroll with the mouse wheel, as a person does, until every one of
 * ``targets`` is out of view: up to the top of the page, or down to its end
 * if one is still in view at the top.
 */
async function wheelOutOfView(page: Page, targets: Locator[]): Promise<void> {
  const size = page.viewportSize()!;
  await page.mouse.move(size.width / 2, size.height / 2);
  for (const deltaY of [-20_000, 20_000, 20_000]) {
    await page.mouse.wheel(0, deltaY);
    await waitForScrollToSettle(page, targets[0]);
    let seen = false;
    for (const target of targets) {
      seen ||= await inView(page, target);
    }
    if (!seen) {
      return;
    }
  }
  throw new Error("the page is too short to scroll the run's controls out of view");
}

async function expectFocusNotOnPage(page: Page): Promise<void> {
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          document.activeElement !== null &&
          document.activeElement !== document.body &&
          document.activeElement !== document.documentElement,
      ),
    )
    .toBe(true);
}

for (const viewport of VIEWPORTS) {
  const size = `${viewport.width}x${viewport.height}`;

  test(`a lost reply to Stop says outcome unknown beside the controls, in view, at ${size}`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey, viewport);
    const sent = recordCommands(page);
    // Lose Stop's request once: the engine never sees it.
    await page.route(
      "**/api/v1/commands",
      async (route) => {
        if ((route.request().postData() ?? "").includes('"paper.disarm"')) {
          await route.abort("failed");
        } else {
          await route.fallback();
        }
      },
      { times: 1 },
    );

    const controls = page.getByRole("group", { name: "Control the run" });
    const stop = controls.getByRole("button", { name: "Stop paper run", exact: true });
    await stop.click();

    const unknown = controls.getByTestId("paper-status-unknown");
    await expect(unknown).toHaveText(
      "Stop paper run outcome unknown: Krellbot didn't answer. " +
        "Refresh status to see the server state before retrying.",
    );
    await expect(unknown).toHaveAttribute("role", "alert");
    await expectInViewport(page, unknown);
    await expectInViewport(page, page.getByRole("button", { name: "Refresh status", exact: true }), WHOLE_PIXELS);
    await expect(page.getByTestId("paper-status-error")).toHaveCount(0);
    await expectFocusNotOnPage(page);
    await expect(page.getByRole("button", { name: "Refresh status", exact: true })).toBeFocused();
    // No retry is offered before a fresh read.
    await expect(stop).toBeDisabled();
    expect(sent).toEqual(["paper.disarm"]);

    // The fresh read shows the run still going, and offers Stop again.
    await page.getByRole("button", { name: "Refresh status", exact: true }).click();
    await expect(unknown).toHaveCount(0);
    await expect(stop).toBeEnabled();
    await expect(page.getByTestId("paper-status-pack")).toBeVisible();
    await expectFocusNotOnPage(page);
    expect(sent).toEqual(["paper.disarm"]);
    journey.assertGuards();
  });

  test(`a held reply to Pause says outcome unknown within about 10 seconds, then settles on the engine's state, at ${size}`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey, viewport);
    const sent = recordCommands(page);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    // Hold Pause's request, unanswered, until released; then the engine gets it.
    await page.route("**/api/v1/commands", async (route) => {
      if ((route.request().postData() ?? "").includes('"paper.pause_entries"')) {
        await gate;
      }
      await route.fallback();
    });

    const controls = page.getByRole("group", { name: "Control the run" });
    const refresh = page.getByRole("button", { name: "Refresh status", exact: true });
    const entries = page.getByTestId("paper-status-entries");
    await expect(entries).toHaveText(/^Entries active/);
    const pressedAt = Date.now();
    await controls.getByRole("button", { name: "Pause new buys (doesn't sell)", exact: true }).click();
    await expect(controls.getByRole("button", { name: "Pausing…", exact: true })).toBeDisabled();
    // The pressed control is disabled; focus stays with the press.
    await expectFocusNotOnPage(page);
    await expect(refresh).toBeFocused();

    // Refresh status reads on its own while Pause waits.
    await expect(refresh).toBeEnabled();
    const read = page.waitForResponse(
      (response) => new URL(response.url()).pathname === "/api/v1/paper/status" && response.ok(),
    );
    await refresh.click();
    await read;
    await expect(entries).toHaveText(/^Entries active/);
    await expect(controls.getByRole("button", { name: "Pausing…", exact: true })).toBeDisabled();

    const unknown = controls.getByTestId("paper-status-unknown");
    await expect(unknown).toHaveText(
      "Pause new buys outcome unknown: no reply after 10 seconds. " +
        "Refresh status to see the server state before retrying.",
      { timeout: BOUND_MS + 3_000 },
    );
    const saidAfter = Date.now() - pressedAt;
    expect(saidAfter).toBeGreaterThanOrEqual(BOUND_MS - 500);
    expect(saidAfter).toBeLessThanOrEqual(BOUND_MS + 2_500);
    await expectInViewport(page, unknown);
    await expectInViewport(page, refresh, WHOLE_PIXELS);
    await expectFocusNotOnPage(page);
    for (const name of ["Pause new buys (doesn't sell)", "Resume new buys", "Stop paper run"]) {
      await expect(controls.getByRole("button", { name, exact: true })).toBeDisabled();
    }
    expect(sent).toEqual(["paper.pause_entries"]);

    // A read that starts now offers the commands again, as the engine has them.
    await refresh.click();
    await expect(unknown).toHaveCount(0);
    await expect(controls.getByRole("button", { name: "Pause new buys (doesn't sell)", exact: true })).toBeEnabled();
    await expect(entries).toHaveText(/^Entries active/);
    await expectFocusNotOnPage(page);

    // The held request goes through now: the panel settles on what the engine did.
    release();
    await expect(entries).toHaveText(/^Entries paused/);
    await expect(page.getByTestId("paper-status-unknown")).toHaveCount(0);
    await expect(page.getByTestId("paper-status-error")).toHaveCount(0);
    await expectFocusNotOnPage(page);
    expect(sent).toEqual(["paper.pause_entries"]);
    journey.assertGuards();
  });

  test(`a person who scrolls away while Pause waits is left where they scrolled, at ${size}`, async ({
    journey,
  }) => {
    const page = await openRunWithPaperRunGoing(journey, viewport);
    const sent = recordCommands(page);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/v1/commands", async (route) => {
      if ((route.request().postData() ?? "").includes('"paper.pause_entries"')) {
        await gate;
      }
      await route.fallback();
    });

    const controls = page.getByRole("group", { name: "Control the run" });
    const refresh = page.getByRole("button", { name: "Refresh status", exact: true });
    await controls.getByRole("button", { name: "Pause new buys (doesn't sell)", exact: true }).click();
    await expect(controls.getByRole("button", { name: "Pausing…", exact: true })).toBeDisabled();
    await expect(refresh).toBeFocused();

    // The person scrolls the run's controls, and Refresh status, out of view while Pause waits.
    await wheelOutOfView(page, [controls, refresh]);
    const unknown = controls.getByTestId("paper-status-unknown");
    await expect(unknown).toHaveText(
      "Pause new buys outcome unknown: no reply after 10 seconds. " +
        "Refresh status to see the server state before retrying.",
      { timeout: BOUND_MS + 3_000 },
    );
    await waitForScrollToSettle(page, controls);
    // Not pulled back to what was said, nor to Refresh status; focus stays with the press.
    expect(await inView(page, unknown)).toBe(false);
    expect(await inView(page, refresh)).toBe(false);
    await expect(refresh).toBeFocused();

    // Nor when the held reply lands late.
    release();
    await expect(controls.getByTestId("paper-status-confirmed-late")).toHaveText(
      "Pause new buys confirmed. The reply came late.",
    );
    await waitForScrollToSettle(page, controls);
    expect(await inView(page, controls)).toBe(false);
    expect(await inView(page, refresh)).toBe(false);
    await expect(page.getByTestId("paper-status-entries")).toHaveText(/^Entries paused/);
    await expectFocusNotOnPage(page);
    expect(sent).toEqual(["paper.pause_entries"]);
    journey.assertGuards();
  });
}
