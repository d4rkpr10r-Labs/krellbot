/**
 * J11.3 (M41) What your bot did and why, against the real guarded engine.
 *
 * A new journey beside J11.1 and J11.2, which it leaves as they are. As in
 * J11.1, the person saves and checks the free starter "Dual MA crossover" in
 * Strategies and arms it on paper from Guided Run, on its own market,
 * Kraken's SUI/USD. Guided Run's watch step then says, from the engine's own
 * forward paper ledger, that the bot hasn't checked the market yet. One
 * offline market check runs over the committed synthetic candles J11.1 uses
 * (tests/fixtures/candles/kraken_SUIUSD_1h_ma_cross_synthetic.csv), whose
 * last bar is the starter's moving-average cross, so the run makes one
 * simulated buy. When the watch step's health read reports that check, the
 * panel lists it by itself: what the bot did in plain words, the reason the
 * engine recorded, and the exact record in a closed Details. It sits beside
 * the run at 1440×900 and under it at 390×844.
 *
 * No network: the guards fail any off-loopback request, and the only market
 * data is the committed fixture. Nothing here is market performance.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "../e2e/journey-harness/journey-harness";
import { REPO_ROOT } from "../e2e/journey-harness/spawn-layer";
import { clickNav, readJournalTicks, readRevisionId, validateRevision } from "./helpers/journey-steps";
import { tickPaper } from "./helpers/paper-steps";

const STARTER_ID = "starter-dual-ma-crossover";
const FIXTURE = join(REPO_ROOT, "tests", "fixtures", "candles", "kraken_SUIUSD_1h_ma_cross_synthetic.csv");
/** The health read the watch step shares with Advanced runs every 30 seconds. */
const NEXT_HEALTH_READ = 45_000;
const EMPTY =
  "Your bot hasn't checked the market yet. Each check will show up here with what it did and why.";

test.beforeEach(async ({ journey }) => {
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

/** Pick the free starter in Strategies, save it, and check it. Returns its revision id. */
async function saveAndCheckStarter(page: Page): Promise<string> {
  await clickNav(page, "Strategies");
  const picker = page.getByTestId("starter-picker");
  await picker.scrollIntoViewIfNeeded();
  const starter = page.getByTestId(`starter-picker-item-${STARTER_ID}`);
  await starter.waitFor({ state: "visible", timeout: 20_000 });
  await starter.getByRole("button").click();
  await expect(page.getByText("No saved revision yet — Save creates one.")).toBeVisible();
  await page.getByRole("button", { name: /^save$/i }).click();
  await expect(page.getByTestId("editor-revision-id")).toContainText(/revision: \S+/, { timeout: 20_000 });
  await validateRevision(page, "validated");
  return readRevisionId(page);
}

/** Arm the checked starter on its own market from Guided Run, with the default limits. */
async function armFromGuidedRun(page: Page, revision: string): Promise<void> {
  await clickNav(page, "Run");
  const guided = page.getByTestId("run-guided");
  await expect(guided).toBeVisible();
  await page.getByTestId(`run-guided-strategy-${revision}`).getByRole("radio").check();
  await page.getByTestId("run-guided-next").click();
  await expect(guided).toHaveAttribute("data-guided-step", "market");
  await expect(page.getByTestId("run-guided-market-kraken-SUIUSD").getByRole("radio")).toBeChecked();
  await page.getByTestId("run-guided-next").click();
  await expect(guided).toHaveAttribute("data-guided-step", "limits");
  await page.getByTestId("run-guided-next").click();
  await expect(guided).toHaveAttribute("data-guided-step", "review");
  await page.getByTestId("run-guided-arm").click();
  await expect(guided).toHaveAttribute("data-guided-step", "watch");
}

/** Closes of the committed fixture, in order. */
function fixtureCloses(): number[] {
  return readFileSync(FIXTURE, "utf8")
    .trim()
    .split("\n")
    .slice(1)
    .map((line) => Number(line.split(",")[4]));
}

async function noSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
}

async function boxes(page: Page, panel: Locator) {
  const running = page.getByTestId("run-guided-running");
  const [panelBox, factsBox, linkBox] = await Promise.all([
    panel.boundingBox(),
    running.locator(".kbot-guided-run__facts").boundingBox(),
    running.getByTestId("run-guided-advanced-link").boundingBox(),
  ]);
  if (!panelBox || !factsBox || !linkBox) throw new Error("the watch step isn't laid out");
  return { panelBox, factsBox, linkBox };
}

test("J11.3 After a market check on the committed candles, Guided Run lists what my paper bot did and why, from the engine's own records, beside the run on a desktop and under it on a phone", async ({
  journey,
}) => {
  const page = journey.page;
  const home = journey.workstation.homeDir;
  await page.setViewportSize({ width: 1440, height: 900 });
  const revision = await saveAndCheckStarter(page);
  await armFromGuidedRun(page, revision);

  // Before any market check: the engine's ledger has only the arm.
  const watch = page.getByTestId("run-guided-running");
  await expect(watch.getByTestId("run-guided-watch-strategy")).toBeVisible();
  const panel = watch.getByTestId("run-guided-activity");
  await expect(panel.getByRole("heading", { name: "What your bot did and why", exact: true })).toBeVisible();
  await expect(panel.getByText("Paper · simulated", { exact: true })).toHaveCount(1);
  await expect(panel.getByTestId("run-guided-activity-empty")).toHaveText(EMPTY);

  // One offline market check, written after the arm's second, as a scheduled check always is.
  const config = JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
  expect(config.armed).toHaveLength(1);
  expect(config.armed[0]).toMatchObject({ venue: "kraken", pair: "SUIUSD", mode: "paper", pack_id: STARTER_ID });
  const armedAt = Number(config.armed[0].armed_at_ts);
  await expect.poll(() => Math.floor(Date.now() / 1000), { timeout: 5_000 }).toBeGreaterThan(armedAt);
  tickPaper(journey, fixtureCloses());
  const ticks = readJournalTicks(home);
  expect(ticks).toHaveLength(1);
  const bought = ticks[0].detail;
  expect(bought.reason).toBe("entry");
  expect(Number(bought.entry_qty)).toBeGreaterThan(0);

  // The panel picks the check up by itself, in plain words, with the recorded reason.
  const rows = panel.getByTestId("run-guided-activity-check");
  await expect(rows).toHaveCount(1, { timeout: NEXT_HEALTH_READ });
  await expect(panel.getByTestId("run-guided-activity-empty")).toHaveCount(0);
  await expect(rows.first().getByTestId("run-guided-activity-did")).toHaveText(/^Bought \S+ · holding \S+\.$/);
  await expect(rows.first().getByTestId("run-guided-activity-why")).toHaveText("Why: buy signal.");
  await expect(rows.first().locator("time")).toHaveAttribute("datetime", /^\d{4}-\d\d-\d\dT/);
  await expect(panel.getByTestId("run-guided-activity-missing")).toHaveCount(0);
  await expect(panel.getByTestId("run-guided-activity-unmatched")).toHaveCount(0);

  // The exact record, quantities as the engine wrote them, waits in a closed Details.
  const details = rows.first().getByTestId("run-guided-activity-details");
  await expect(details).not.toHaveAttribute("open", /.*/);
  await details.locator("summary").click();
  await expect(details).toContainText(`"entry_qty": "${String(bought.entry_qty)}"`);
  await expect(details).toContainText(`"pack": "${STARTER_ID}"`);
  await details.locator("summary").click();

  // Beside the run on a desktop.
  let placed = await boxes(page, panel);
  expect(placed.panelBox.x).toBeGreaterThanOrEqual(placed.factsBox.x + placed.factsBox.width);
  expect(placed.panelBox.y).toBeLessThan(placed.factsBox.y + placed.factsBox.height);
  await noSidewaysScroll(page);

  // Under the run and its actions on a phone.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(rows).toHaveCount(1);
  placed = await boxes(page, panel);
  expect(placed.panelBox.y).toBeGreaterThanOrEqual(placed.linkBox.y + placed.linkBox.height);
  await noSidewaysScroll(page);
});
