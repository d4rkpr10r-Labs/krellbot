import { writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect, runGuardedCli, type JourneyScope } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";
import { FIXTURE_CLOCK_START_MS } from "../journeys/helpers/prediction-fixtures";

// The fixture workstation's clock moves only when its fake prediction venues are read
// (tests/fakes/prediction_workstation.py), so a book recorded a second before the clock starts the account, and one
// restart moves the clock past the books recorded after the start. Up to 20 seconds of drift on either side of the
// restart leaves every answer below the same. Every book is synthetic, written by the real recorder through a fake
// public read: nothing is fetched, and no result is market performance. Record due books is never pressed, so no public
// read is attempted.
test.use({ predictionVenueFixtures: true });

const T0 = FIXTURE_CLOCK_START_MS;
const MARKET = "Maker account for coinbase ETH-USD";

/** Append one Coinbase ETH-USD book as the recorder does, recorded at `at` with exchange sequence `number`. */
function record(journey: JourneyScope, bids: string, asks: string, at: number, number: number, watch = false) {
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "import pytest",
    "from krellbot.application.spot_capture import SpotCaptureService",
    "from tests.test_maker_quote_lifecycle import record",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    ...(watch ? ["SpotCaptureService(home).watch('coinbase', 'ETH-USD', True)"] : []),
    `record(home, pytest.MonkeyPatch(), [(${bids}, ${asks})], start=${at}, numbers=[${number}])`,
  ].join("\n")], { home: journey.workstation.homeDir, commandLog: journey.workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
}

/** Run, advanced view: the spot books, the market, the recorder and its maker account. */
async function open(page: Page, journey: JourneyScope): Promise<Locator> {
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByText("Spot order books", { exact: true }).click();
  await page.getByLabel("Spot venue").selectOption("coinbase");
  await page.getByLabel("Spot pair").fill("ETH-USD");
  await page.getByText("Record watched pairs", { exact: true }).click();
  await page.getByText(MARKET, { exact: true }).click();
  return page.getByRole("region", { name: MARKET, exact: true });
}

async function fits(page: Page, panel: Locator) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await panel.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await expect(panel).not.toContainText("undefined");
}

test("a paper maker account starts, quotes, fills and closes into recorded bids, one book per step", async ({ journey }) => {
  const { page } = journey;
  record(journey, "[('99', '3')]", "[('101', '2')]", T0 - 1_000, 5000, true);
  await chooseAdvancedRunMode(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  let panel = await open(page, journey);
  await expect(panel).toContainText("Nothing advances by itself, no order leaves this computer");
  await expect(panel).toContainText("not real fills or market performance");

  // Nothing is read until asked. Then the start, on the book recorded a second ago: it places nothing.
  await expect(panel.getByRole("group", { name: "Settings for a new account" })).toHaveCount(0);
  await panel.getByRole("button", { name: "Read account" }).click();
  await expect(panel.getByRole("status")).toHaveText("This market has no maker account yet.");
  await panel.getByLabel("Units per quote").fill("2");
  await panel.getByLabel("Reprice threshold (bps)").fill("1000");
  await panel.getByRole("button", { name: "Start account" }).click();
  await expect(panel.getByRole("status")).toHaveText("Account started · Active · 1 book read · No quotes · Units 0 · Cash 1000");
  await expect(panel).toContainText("The starting book placed nothing.");
  await fits(page, panel);

  // A restart 30 seconds on: the account reads back as it was, and the books recorded since the start can bid.
  writeFileSync(join(journey.workstation.homeDir, "fixture-clock-ms"), String(T0 + 30_000));
  await journey.workstation.restartSameHome();
  await page.setViewportSize({ width: 390, height: 844 });
  panel = await open(page, journey);
  const state = panel.getByRole("status");
  await panel.getByRole("button", { name: "Read account" }).click();
  await expect(state).toHaveText("Active · 1 book read · No quotes · Units 0 · Cash 1000");
  await expect(panel.getByRole("heading", { name: "Account after book #1" })).toBeFocused();

  const step = async (bids: string, asks: string, at: number, number: number, outcome: string) => {
    record(journey, bids, asks, at, number);
    await panel.getByRole("button", { name: "Step on the newest book" }).click();
    await expect(state).toHaveText(outcome);
  };
  await step("[('99', '1'), ('98', '4')]", "[('100', '5')]", T0 + 25_000, 5001,
    "Stepped · Active · 2 books read · Bid 2 at 99 · Units 0 · Cash 1000");
  await step("[('98', '2')]", "[('99', '1'), ('100', '3')]", T0 + 27_000, 5002,
    "Stepped · Active · 3 books read · Bid 1.00000000 at 99 · Units 1.00000000 · Cash 899.81200000");
  await step("[('100', '1.5'), ('99', '1')]", "[('101', '2')]", T0 + 29_000, 5003,
    "Stepped · Active · 4 books read · Bid 1.00000000 at 99 · Offer 1.00000000 at 101 · Units 1.00000000 · Cash 899.81200000");
  await expect(panel.getByRole("region", { name: "Resting paper quotes" })).toContainText("Offer");
  await expect(panel).toContainText("Cash 899.81200000, of which 100.18800000000 is held back for the bid.");
  // The state shows once: the live region's outcome stands in for the account's own line.
  expect(await panel.evaluate((node) => (node.textContent ?? "").split("4 books read ·").length - 1)).toBe(1);
  await fits(page, panel);
  for (const target of [
    panel.getByRole("button", { name: "Read account" }),
    panel.getByRole("button", { name: "Step on the newest book" }),
    panel.getByLabel(/^Type CLOSE to /),
    panel.getByRole("button", { name: "Request close" }),
    page.getByText(MARKET, { exact: true }),
    panel.getByText("How this account fills", { exact: true }),
  ])
    expect((await target.boundingBox())?.height).toBeGreaterThanOrEqual(44);

  // The close by keyboard: it waits for the word, cancels both quotes, and later books sell into their bids.
  await panel.getByLabel(/^Type CLOSE to /).focus();
  await page.keyboard.type("CLOSE");
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("button", { name: "Request close" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(state).toHaveText("Close requested · Closing · 4 books read · No quotes · Units 1.00000000 · Cash 899.81200000");
  await expect(panel).toContainText("each step sells what the account holds into the bids that book shows");
  await step("[('99', '0.5')]", "[('100', '5')]", T0 + 29_500, 5004,
    "Stepped · Closing · 5 books read · No quotes · Units 0.50000000 · Cash 948.71800000");
  await expect(panel).toContainText("This step sold 0.50000000 at 99 into the bids this book showed");
  await expect(panel.getByRole("region", { name: "Simulated fills in the last step" })).toContainText("Sale into a bid");
  await step("[('99', '0.5'), ('98', '1')]", "[('100', '5')]", T0 + 30_000, 5005,
    "Stepped · Closed · 6 books read · No quotes · Units 0.00000000 · Cash 997.13000000");
  await expect(panel.getByRole("region", { name: "Simulated fills in the last step" })).toContainText("0.50000000 at 98");
  await expect(panel).toContainText("This account takes no more steps.");
  await expect(panel.getByRole("button", { name: "Step on the newest book" })).toHaveCount(0);
  await fits(page, panel);
  await page.setViewportSize({ width: 1440, height: 900 });
  await fits(page, panel);
  journey.assertGuards();
});
