import {test, expect} from "./journey-harness/journey-harness";
import {clickNav} from "../journeys/helpers/journey-steps";

const HOUR = 3_600_000;

/** Made-up SUI/USD bars: it holds 11 and dips to 9.5 on the third, through the 10 USD level. */
const TAPE = {
  venue: "kraken", pair: "SUIUSD", timeframe: "1h", cash: "1000", fee_bps: 20,
  frames: [11, 11, 11, 11].map((price, i) => ({
    ts_ms: i * HOUR, open: String(price), high: String(price), low: i === 2 ? "9.5" : String(price),
    close: String(price), volume: "10",
  })),
};

test("a plan example opens by keyboard as a draft on a phone, then saves, validates and replays, and never arms", async ({journey}) => {
  const {page, workstation} = journey;
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");

  const examples = page.getByTestId("plan-examples");
  const summary = examples.locator("summary");
  await summary.scrollIntoViewIfNeeded();
  expect((await summary.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await summary.focus();
  await page.keyboard.press("Enter");
  const choice = examples.getByLabel("Example plan");
  await choice.selectOption({label: "Grid on candles"});
  const open = examples.getByRole("button", {name: "Open Grid on candles as a draft"});
  for (const control of [choice, open]) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  await expect(examples.getByTestId("plan-examples-facts")).toContainText("Replay only, on a recording you supply.");
  await open.focus();
  await page.keyboard.press("Enter");
  await expect(examples.getByRole("status")).toHaveText(
    "Grid on candles is in the editor as a new draft. Nothing is saved or started yet. Its rules are in Technical JSON.",
  );
  await expect(page.getByTestId("editor-revision-id")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);

  await page.getByRole("button", {name: "Save", exact: true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await page.getByRole("button", {name: "Validate", exact: true}).click();
  const replay = page.getByRole("region", {name: "Grid replay", exact: true});
  await replay.getByLabel("Recording JSON").fill(JSON.stringify(TAPE));
  await replay.getByRole("button", {name: "Replay grid"}).click();
  await expect(replay).toContainText("1 simulated fill");
  await expect(replay).toContainText("Simulated on this recording. Not market performance.");
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
