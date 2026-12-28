import { writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, libraryRowFor, openLibrary, openTechnicalJson, readRevisionId } from "../journeys/helpers/journey-steps";
import { FIXTURE_CLOCK_START_MS } from "../journeys/helpers/prediction-fixtures";

// The fixture workstation holds its clock still, so the last starting bar closes at its start and each restart can move
// the clock past the next bar's close (tests/fakes/prediction_workstation.py). Every bar is synthetic fixture data, and
// no result is market performance.
test.use({ predictionVenueFixtures: true });

const HOUR = 3_600_000;
const MINUTE = 60_000;
type Kind = "grid" | "basket" | "margin";

// The forward paper tests' plans and bars, moved so bar 2 closes when the fixture clock starts.
const FIXTURES = [
  "import json",
  "from tests.test_basket_replay import basket",
  "from tests.test_forward_basket import two_markets",
  "from tests.test_forward_grid import H",
  "from tests.test_forward_margin import tape",
  "from tests.test_grid_replay import pack, recording",
  "from tests.test_margin_replay import plan",
  `shift = ${FIXTURE_CLOCK_START_MS} - 3 * H`,
  "def moved(rows): return [{**row, 'ts_ms': row['ts_ms'] + shift} for row in rows]",
  "def grid():",
  "    r = recording()",
  "    bar = lambda i: {**{k: r[k] for k in ('venue', 'pair', 'timeframe')}, 'frames': moved(r['frames'][i:i + 1])}",
  "    return [pack(), {**r, 'frames': moved(r['frames'][:3])}, [bar(i) for i in (3, 4, 5)]]",
  "def shared():",
  "    r = two_markets()",
  "    series = lambda a, b: {p: moved(rows[a:b]) for p, rows in r['series'].items()}",
  "    bar = lambda i: {'venue': r['venue'], 'timeframe': r['timeframe'], 'series': series(i, i + 1)}",
  "    return [basket(), {**r, 'series': series(0, 3)}, [bar(i) for i in (3, 4, 5)]]",
  "def margin():",
  "    r = tape()",
  "    due = lambda test: moved([row for row in r['rates'] if test(row['ts_ms'])])",
  "    terms = {**r['instrument'], 'first_rate_ms': r['instrument']['first_rate_ms'] + shift}",
  "    start = {**r, 'frames': moved(r['frames'][:3]), 'marks': moved(r['marks'][:3]),",
  "             'rates': due(lambda t: t < 3 * H), 'instrument': terms}",
  "    bar = lambda i: {**{k: r[k] for k in ('venue', 'pair', 'timeframe')}, 'frames': moved(r['frames'][i:i + 1]),",
  "                     'marks': moved(r['marks'][i:i + 1]), 'rates': due(lambda t: t == i * H)}",
  "    return [plan(), start, [bar(i) for i in (3, 4, 5)]]",
  "print(json.dumps({'grid': grid(), 'basket': shared(), 'margin': margin()}))",
].join("\n");

// The fills each account holds after its first bar, and once its close has sold.
const FILLS: Record<Kind, [string, string]> = {
  grid: ["1 simulated fill", "2 simulated fills"],
  basket: ["2 simulated fills", "5 simulated fills"],
  margin: ["1 simulated fill", "2 simulated fills"],
};

async function sendBars(panel: Locator, bars: unknown, button: string) {
  await panel.getByLabel(/^(Starting bars|Next bar) JSON$/).fill(JSON.stringify(bars));
  await panel.getByRole("button", { name: button, exact: true }).click();
}

async function restartAt(page: Page, journey: { workstation: { homeDir: string; baseURL: string; restartSameHome(): Promise<string> };
  waitForSessionReady(page: Page): Promise<void> }, ms: number, revision: string) {
  writeFileSync(join(journey.workstation.homeDir, "fixture-clock-ms"), String(ms));
  await journey.workstation.restartSameHome();
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await openLibrary(page);
  await libraryRowFor(page, revision).getByRole("button", { name: /reopen/i }).click();
  await expect(page.getByTestId("editor-revision-id")).toContainText(`revision: ${revision} (`);
}

async function fits(page: Page, panel: Locator) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await expect(panel).not.toContainText("undefined");
}

for (const kind of ["grid", "basket", "margin"] as const) {
  test(`a ${kind} forward paper account starts, takes its next bar after a restart, and closes after another`, async ({ journey }) => {
    const { page, workstation } = journey;
    const source = runGuardedCli(["-c", FIXTURES], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(source.status, source.stderr).toBe(0);
    const [plan, start, bars] = JSON.parse(source.stdout)[kind];
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    await page.getByRole("button", { name: "Create new owned strategy", exact: true }).click();
    await (await openTechnicalJson(page)).fill(JSON.stringify(plan));
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("editor-revision-id")).toBeVisible();
    const revision = await readRevisionId(page);
    await page.getByRole("button", { name: "Validate", exact: true }).click();
    const panel = page.getByRole("region", { name: "Forward paper account", exact: true });
    const state = panel.getByRole("status");
    await expect(panel).toContainText("Nothing advances by itself, and no order leaves this computer.");

    // Nothing is read until asked. Then the start: the warm-up bars, ending with the bar that just closed.
    await expect(panel.getByLabel("Starting bars JSON")).toHaveCount(0);
    await panel.getByRole("button", { name: "Read account" }).click();
    await expect(state).toHaveText("This revision has no forward paper account yet.");
    await sendBars(panel, start, "Start account");
    await expect(state).toContainText("Account started · Active · 3 bars · 0 simulated fills");
    await expect(panel.getByRole("heading", { name: "Account result" })).toBeVisible();
    await fits(page, panel);

    // A restart five minutes after the next bar closed: the account reads back as it was and takes that bar.
    await restartAt(page, journey, FIXTURE_CLOCK_START_MS + HOUR + 5 * MINUTE, revision);
    await page.setViewportSize({ width: 390, height: 844 });
    await panel.getByRole("button", { name: "Read account" }).click();
    await expect(state).toContainText("Active · 3 bars · 0 simulated fills");
    await expect(panel.getByRole("heading", { name: "Account result" })).toBeFocused();
    await expect(panel).toContainText(`(ts_ms ${FIXTURE_CLOCK_START_MS}). Send it after it closes at`);
    await sendBars(panel, bars[0], "Add next bar");
    await expect(state).toContainText(`Bar added · Active · 4 bars · ${FILLS[kind][0]}`);
    // The state shows once: the live region's outcome stands in for the account's own line.
    expect(await panel.evaluate(node => (node.textContent ?? "").split("4 bars ·").length - 1)).toBe(1);
    await fits(page, panel);
    const what = panel.getByText("What to send for each bar");
    for (const target of [panel.getByRole("button", { name: "Read account" }), panel.getByRole("button", { name: "Add next bar" }),
      panel.getByLabel("Next bar JSON"), panel.getByLabel(/^Type CLOSE to /), panel.getByRole("button", { name: "Request close" }), what])
      expect((await target.boundingBox())?.height).toBeGreaterThanOrEqual(44);

    // The close by keyboard: it waits for the word, then sells at the first open after the request.
    const confirm = panel.getByLabel(/^Type CLOSE to /);
    await confirm.focus();
    await page.keyboard.type("CLOSE");
    await page.keyboard.press("Tab");
    await expect(panel.getByRole("button", { name: "Request close" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(state).toContainText("Close requested · Closing · 4 bars");
    await expect(panel).toContainText("Keep sending bars until this reads closed");

    // Another restart after two more bars closed: the late bar still counts, and the next one sells.
    await restartAt(page, journey, FIXTURE_CLOCK_START_MS + 3 * HOUR + 5 * MINUTE, revision);
    await panel.getByRole("button", { name: "Read account" }).click();
    await expect(state).toContainText("Closing · 4 bars");
    await sendBars(panel, bars[1], "Add next bar");
    await expect(state).toContainText("Bar added · Closing · 5 bars");
    await sendBars(panel, bars[2], "Add next bar");
    await expect(state).toContainText(`Bar added · Closed · 6 bars · ${FILLS[kind][1]}`);
    await expect(panel).toContainText("This account takes no more bars");
    await expect(panel).toContainText("account close");
    // With everything sold there is no drift band to be in.
    await expect(panel).not.toContainText("drift band");
    await expect(panel.getByRole("button", { name: "Add next bar" })).toHaveCount(0);
    await fits(page, panel);
    await page.setViewportSize({ width: 1440, height: 900 });
    await fits(page, panel);
    await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
    journey.assertGuards();
  });
}
