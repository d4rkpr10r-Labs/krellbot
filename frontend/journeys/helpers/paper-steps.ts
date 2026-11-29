import {expect, test, type Page} from "@playwright/test";
import {readFileSync, writeFileSync, readdirSync, statSync, existsSync} from "node:fs";
import {basename, join} from "node:path";
import {runGuardedCli, type JourneyScope} from "../../e2e/journey-harness/journey-harness";
import {
  clickNav,
  saveJson,
  skipFirstRunCoach,
  validateRevision,
  SMA_CROSS_FIXTURE_JSON,
} from "./journey-steps";

export async function armPaper(page: Page, balance = "1000") {
  await clickNav(page, "Strategies");
  const revision = await saveJson(page, SMA_CROSS_FIXTURE_JSON);
  await validateRevision(page, "validated");
  await page.getByTestId("editor-open-in-run").click();
  await expect(page.getByTestId("paper-arm-form")).toBeVisible();
  await page.locator("#paper-arm-venue").selectOption("kraken");
  await page.locator("#paper-arm-balance").fill(balance);
  await page.getByTestId("paper-arm-submit").click();
  await expect(page.getByTestId("paper-status-entries")).toContainText(/active/i);
  return revision;
}

function assertOfflineTickScenario(): void {
  if (!/^(J5\.3|J6\.1|J6\.2|J10\.\d+|J11\.\d+)\b/.test(test.info().title)) throw new Error("Offline CLI ticks are authorized only in J5.3/J6.1/J6.2/J10.x/J11.x");
}

function offlineTick(journey: JourneyScope, venue: string, path: string) {
  const result = runGuardedCli(["-m","krellbot","tick","--venue",venue,"--offline-candles",path], {home: journey.workstation.homeDir, commandLog: journey.workstation.commandLog});
  expect(result.status, result.stderr+result.stdout).toBe(0);
  return result;
}

export function tickPaper(journey: JourneyScope, closes: number[]) {
  assertOfflineTickScenario();
  const path = join(journey.workstation.homeDir, "data", `progressive-${closes.length}.csv`);
  const rows = closes.map((close, i) => `${1700000000000+i*3600000},${close},${close+0.01},${close-0.01},${close},100`);
  writeFileSync(path, "ts_ms,open,high,low,close,volume\n"+rows.join("\n")+"\n");
  return offlineTick(journey, "kraken", path);
}

/**
 * Tick `venue` over the first `bars` rows of a committed candle fixture, the
 * day so far as an hourly tick would read it. Each call adds one closed bar
 * for the engine to act on; the same guard as `tickPaper` applies.
 */
export function tickPaperFixture(journey: JourneyScope, fixture: string, bars: number, venue = "kraken") {
  assertOfflineTickScenario();
  const [header, ...rows] = readFileSync(fixture, "utf8").trimEnd().split("\n");
  if (!Number.isInteger(bars) || bars < 1 || bars > rows.length) throw new Error(`${basename(fixture)} has ${rows.length} bars, not ${bars}`);
  const path = join(journey.workstation.homeDir, "data", `${basename(fixture, ".csv")}-${String(bars).padStart(2, "0")}.csv`);
  writeFileSync(path, [header, ...rows.slice(0, bars)].join("\n")+"\n");
  return offlineTick(journey, venue, path);
}

export function paperRefresh(page: Page) {
  // Actions live under the first-viewport operator summary (M18.3); do not
  // require them to be a direct child of `__body`.
  return page
    .getByTestId("paper-status-panel")
    .locator(".kbot-paper-status__actions")
    .getByRole("button", {name: "Refresh status", exact: true});
}

/**
 * M18.3 collapses Armed paper run records under Advanced. Expand before
 * asserting row visibility in journeys.
 */
export async function expandArmedRecords(page: Page): Promise<void> {
  const toggle = page.getByTestId("paper-armed-records-disclosure-toggle");
  await expect(toggle).toBeVisible();
  if ((await toggle.getAttribute("aria-expanded")) !== "true") {
    await toggle.click();
  }
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
}

/**
 * M25.6 demotes synthetic rehearsal behind Advanced until a paper pack is
 * armed (forceOpen) or the operator expands it. Journeys that need Start
 * rehearsal on a fresh install must expand first — do not weaken demotion.
 */
export async function expandRehearsalDisclosure(page: Page): Promise<void> {
  // Coach card can sit over Advanced toggles; skip without undoing demotion.
  await skipFirstRunCoach(page);
  const disclosure = page.getByTestId("paper-rehearsal-disclosure");
  await expect(disclosure).toBeVisible();
  const toggle = page.getByTestId("paper-rehearsal-disclosure-toggle");
  if ((await toggle.getAttribute("aria-expanded")) !== "true") {
    await toggle.click();
  }
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("rehearsal-command-start")).toBeVisible();
}

export function quantity(text: string): number {
  const found = text.match(/(?:Position\s*)?(-?\d+(?:\.\d+)?)/i);
  if (!found) throw new Error(`No quantity in ${JSON.stringify(text)}`);
  return Number(found[1]);
}
export async function holdRehearsal(page: Page) {
  await clickNav(page, "Workstation");
  await expandRehearsalDisclosure(page);
  await expect(page.getByTestId("rehearsal-label")).toContainText(/simulated data, not market/i);
  await page.getByTestId("rehearsal-command-start").click();
  await expect.poll(async () => {
    await page.getByTestId("rehearsal-command-refresh").click();
    return quantity(await page.getByTestId("rehearsal-position").innerText());
  }, {timeout: 90_000, intervals:[500,1000]}).toBeGreaterThan(0);
  await page.getByTestId("rehearsal-command-pause").click();
  await expect(page.getByTestId("rehearsal-state-chip")).toContainText("paused");
  await expect(page.getByTestId("rehearsal-label")).toContainText(/simulated/i);
}

export function persistedState(home: string): Record<string,string> {
  const result: Record<string,string> = {};
  function walk(path: string, key: string) {
    if (!existsSync(path)) return;
    if (statSync(path).isDirectory()) for (const child of readdirSync(path).sort()) walk(join(path,child),`${key}/${child}`);
    else if (/\.(json|jsonl)$/.test(path)) result[key] = readFileSync(path,"utf8");
  }
  for (const name of ["config.json","drafts","run","journal","rehearsal/state.json","rehearsal/config.json","rehearsal/run","rehearsal/journal"]) walk(join(home,name),name);
  return result;
}
