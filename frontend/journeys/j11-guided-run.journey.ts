/**
 * J11 (M39.13) A guided paper run from a fresh home, against the real
 * guarded engine.
 *
 * The person saves and checks the free starter "Dual MA crossover" in
 * Strategies (Guided lists only checked strategies), opens Run, which opens
 * Guided for a new person, and walks strategy, market, limits and review. Review arms
 * through the same `paper.arm` command the Advanced form sends, and a watch
 * step shows the run in plain words. One offline market check then runs
 * over committed synthetic candles
 * (tests/fixtures/candles/kraken_SUIUSD_1h_ma_cross_synthetic.csv), whose
 * last bar is the starter's moving-average cross, so the run makes one
 * simulated buy. The watch step picks that up by itself and shows it, with
 * the Paper · simulated label drawn from the engine's reads. "Watch it in
 * Advanced" then shows the same run in Advanced.
 *
 * J11.2 walks Guided with the keyboard alone at phone width.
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
import { cashOnScreen } from "./helpers/cashOnScreen";
import { tickPaper } from "./helpers/paper-steps";

const STARTER_ID = "starter-dual-ma-crossover";
const STARTER_LABEL = "Dual MA crossover (educational example)";
const FIXTURE = join(REPO_ROOT, "tests", "fixtures", "candles", "kraken_SUIUSD_1h_ma_cross_synthetic.csv");
/** The health read the watch step shares with Advanced runs every 30 seconds. */
const NEXT_HEALTH_READ = 45_000;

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

async function openGuidedRun(page: Page): Promise<Locator> {
  await clickNav(page, "Run");
  const guided = page.getByTestId("run-guided");
  await expect(guided).toBeVisible();
  await expect(
    page.getByTestId("run-mode-switch").getByRole("button", { name: "Guided", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  return guided;
}

function fact(page: Page, id: string): Locator {
  return page.getByTestId("run-guided-running").getByTestId(`run-guided-watch-${id}`);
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

/** Press Tab until `target` has focus; every step is a key press. */
async function tabTo(page: Page, target: Locator, limit = 40): Promise<void> {
  for (let i = 0; i < limit; i++) {
    if (await target.evaluate((node) => node === document.activeElement)) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error("Tab never reached the control");
}

test("J11.1 From a fresh home I can check a free starter, arm it on paper from Guided Run, and watch it in plain words. After a market check on the committed candles, it shows the simulated buy labelled paper by the engine, and Advanced shows the same run", async ({
  journey,
}) => {
  const page = journey.page;
  const home = journey.workstation.homeDir;
  await page.setViewportSize({ width: 1440, height: 900 });

  const revision = await saveAndCheckStarter(page);
  const guided = await openGuidedRun(page);

  // Strategy: the checked starter is listed with its market and timeframe.
  const strategy = page.getByTestId(`run-guided-strategy-${revision}`);
  await expect(strategy).toContainText(STARTER_LABEL);
  await expect(strategy).toContainText("kraken SUIUSD · 1h");
  await strategy.getByRole("radio").check();
  await page.getByTestId("run-guided-next").click();

  // Market: the starter's one market, with scheduled public prices.
  await expect(guided).toHaveAttribute("data-guided-step", "market");
  await expect(page.getByTestId("run-guided-market-kraken-SUIUSD").getByRole("radio")).toBeChecked();
  await page.getByTestId("run-guided-next").click();

  // Limits: the default balance, the starter's 25% per buy, a 10% daily loss limit.
  await expect(guided).toHaveAttribute("data-guided-step", "limits");
  await expect(page.getByTestId("run-guided-balance")).toHaveValue("1000");
  await expect(page.getByTestId("run-guided-risk-cap")).toContainText("at most 25% of the balance into each buy, about 250 at the start");
  await page.getByTestId("run-guided-loss-limit").fill("10");
  await page.getByTestId("run-guided-next").click();

  // Review, then arm.
  await expect(guided).toHaveAttribute("data-guided-step", "review");
  await expect(page.getByTestId("run-guided-review")).toContainText(STARTER_LABEL);
  await expect(page.getByTestId("run-guided-review")).toContainText("kraken SUIUSD");
  await expect(page.getByTestId("run-guided-review-loss-limit")).toContainText("10%");
  const arm = page.getByTestId("run-guided-arm");
  await expect(arm).toBeEnabled();
  await arm.click();

  // Watch: the run in plain words, before any market check.
  await expect(guided).toHaveAttribute("data-guided-step", "watch");
  const title = page.getByTestId("run-guided-title");
  await expect(title).toHaveText("Your paper run");
  await expect(title).toBeFocused();
  const watch = page.getByTestId("run-guided-running");
  await expect(fact(page, "strategy")).toContainText(STARTER_LABEL);
  await expect(fact(page, "strategy")).toContainText(STARTER_ID);
  await expect(fact(page, "market")).toContainText("kraken SUIUSD");
  await expect(fact(page, "timeframe")).toContainText("1h, one price bar every hour");
  await expect(fact(page, "entries")).toHaveText(/New buys\s*On$/);
  await expect(fact(page, "last-check")).toContainText("Armed on paper, not checking automatically.");
  await expect(fact(page, "position")).toContainText("No open position. 1000.00 USD of pretend cash.");
  await expect(fact(page, "position")).toContainText("Paper · simulated");
  await expect(fact(page, "pnl")).toContainText("No simulated trades yet, so there is no P&L.");
  await expect(fact(page, "pnl")).toContainText("Paper · simulated");
  await expect(fact(page, "loss-limit")).toContainText("10%, set on this run");
  await expect(watch).toContainText("Paper results are not evidence of live returns.");
  await expect(page.getByTestId("run-guided-progress")).toHaveText("1 paper run going");

  // The engine armed exactly what review showed.
  const config = JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
  expect(config.armed).toHaveLength(1);
  expect(config.armed[0]).toMatchObject({
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: STARTER_ID,
    starting_cash: "1000",
    daily_loss_limit_pct: "10",
  });

  // One offline market check over the committed candles, byte for byte. The
  // engine counts a check for this run only when it is written after the arm's
  // second (`armed_at_ts`), as a scheduled check always is.
  const armedAt = Number(config.armed[0].armed_at_ts);
  await expect.poll(() => Math.floor(Date.now() / 1000), { timeout: 5_000 }).toBeGreaterThan(armedAt);
  const closes = fixtureCloses();
  tickPaper(journey, closes);
  expect(readFileSync(join(home, "data", `progressive-${closes.length}.csv`), "utf8")).toBe(
    readFileSync(FIXTURE, "utf8"),
  );
  const ticks = readJournalTicks(home);
  expect(ticks).toHaveLength(1);
  const bought = ticks[0].detail;
  expect(bought.reason).toBe("entry");
  expect(Number(bought.entry_qty)).toBeGreaterThan(0);
  const state = JSON.parse(readFileSync(join(home, "run", "paper-kraken.json"), "utf8"));
  const fill = state.recent_fills[0] as { qty: string; price: string; side: string };
  expect(fill.side).toBe("buy");
  expect(state.balances.SUI).toBe(bought.owned_qty_after);

  // The watch step updates by itself after the market check.
  // Pretend cash on screen is the wallet's cash to the cent (M39.41); the sentence's title quotes it exactly.
  const position = fact(page, "position");
  await expect(position).toContainText(
    `Holding ${state.balances.SUI} SUI, with ${cashOnScreen(state.balances.USD)} USD of pretend cash left`,
    { timeout: NEXT_HEALTH_READ },
  );
  const titled = position.locator("[title]");
  expect((await titled.count()) > 0 ? await titled.first().getAttribute("title") : await position.innerText()).toContain(
    `Holding ${state.balances.SUI} SUI, with ${state.balances.USD} USD of pretend cash left`,
  );
  await expect(fact(page, "position")).toContainText("Paper · simulated");
  const pnl = fact(page, "pnl");
  await expect(pnl).toContainText(/-\d+(\.\d+)? USD at the last simulated trade/);
  await expect(pnl).toContainText("Paper · simulated");
  // One buy on pretend money: the P&L is its cost, a small part of the trade.
  const shown = Number(/(-\d+(?:\.\d+)?) USD/.exec(await pnl.innerText())![1]);
  expect(shown).toBeLessThan(0);
  expect(Math.abs(shown)).toBeLessThan(Number(fill.qty) * Number(fill.price) * 0.01);
  // The candles are from 2023, and the watch step says the data is out of date.
  const lastCheck = fact(page, "last-check");
  await expect(lastCheck).toContainText("Market data is out of date.");
  await expect(lastCheck).toContainText(/\d{4}/);
  await expect(fact(page, "entries")).toHaveText(/New buys\s*On$/);

  // Advanced shows the same run.
  await watch.getByRole("link", { name: "See every detail in Advanced", exact: true }).click();
  const advanced = page.getByTestId("paper-status-panel");
  await expect(advanced).toBeVisible();
  await expect(page.getByTestId("paper-status-pack")).toContainText(`${STARTER_ID} on kraken SUIUSD`);
  await expect(page.getByTestId("paper-position")).toContainText(String(state.balances.SUI));
  await expect(page.getByTestId("paper-status-entries")).toContainText(/active/i);
  await expect(
    page.getByTestId("run-mode-switch").getByRole("button", { name: "Advanced", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  // Watching in Advanced is for this visit; Run still opens Guided next time.
  expect(await page.evaluate(() => window.localStorage.getItem("krellbot.run.mode.v1"))).toBeNull();
  await clickNav(page, "Workspace");
  await clickNav(page, "Run");
  await expect(guided).toHaveAttribute("data-guided-step", "watch");
  await expect(fact(page, "position")).toContainText(`Holding ${state.balances.SUI} SUI`);
});

test("J11.2 At phone width, with the keyboard alone, I can arm a checked starter from Guided Run and reach Advanced from the watch step", async ({
  journey,
}) => {
  const page = journey.page;
  await page.setViewportSize({ width: 1440, height: 900 });
  const revision = await saveAndCheckStarter(page);
  await page.setViewportSize({ width: 390, height: 844 });
  const guided = await openGuidedRun(page);
  const next = page.getByTestId("run-guided-next");
  const title = page.getByTestId("run-guided-title");

  const radio = page.getByTestId(`run-guided-strategy-${revision}`).getByRole("radio");
  await expect(radio).toBeVisible();
  await page.getByTestId("run-mode-switch").getByRole("button", { name: "Guided", exact: true }).focus();
  await tabTo(page, radio);
  await page.keyboard.press("Space");
  await expect(radio).toBeChecked();
  await tabTo(page, next);
  await page.keyboard.press("Enter");
  await expect(guided).toHaveAttribute("data-guided-step", "market");
  await expect(title).toBeFocused();

  await tabTo(page, next);
  await page.keyboard.press("Enter");
  await expect(guided).toHaveAttribute("data-guided-step", "limits");
  await expect(title).toBeFocused();

  await tabTo(page, next);
  await page.keyboard.press("Enter");
  await expect(guided).toHaveAttribute("data-guided-step", "review");
  await expect(title).toBeFocused();
  await noSidewaysScroll(page);
  const arm = page.getByTestId("run-guided-arm");
  await expect(arm).toBeEnabled();
  for (const control of [arm, page.getByTestId("run-guided-back")]) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  await tabTo(page, arm);
  await page.keyboard.press("Enter");

  await expect(guided).toHaveAttribute("data-guided-step", "watch");
  await expect(title).toHaveText("Your paper run");
  await expect(title).toBeFocused();
  await expect(fact(page, "market")).toContainText("kraken SUIUSD");
  await expect(fact(page, "position")).toContainText("No open position");
  await noSidewaysScroll(page);
  const watchInAdvanced = page
    .getByTestId("run-guided-running")
    .getByRole("link", { name: "See every detail in Advanced", exact: true });
  expect((await watchInAdvanced.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await tabTo(page, watchInAdvanced);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("paper-status-panel")).toBeVisible();
  await expect(page.getByTestId("paper-status-pack")).toContainText(`${STARTER_ID} on kraken SUIUSD`);
});
