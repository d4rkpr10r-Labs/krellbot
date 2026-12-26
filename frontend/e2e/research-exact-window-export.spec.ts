import { readFileSync } from "node:fs";
import { test, expect } from "./journey-harness/journey-harness";
import {
  clickNav, saveJson, validateRevision, runResearch, waitForResearchResult, SMA_CROSS_FIXTURE_JSON, COMMITTED_CANDLE_CSV,
} from "../journeys/helpers/journey-steps";

test("Export exact window saves the receipt on screen with the first and last bars its run scored", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await saveJson(page, SMA_CROSS_FIXTURE_JSON);
  await validateRevision(page, "validated");
  await clickNav(page, "Research");
  // The second through the fifth hourly bar of the committed synthetic candles.
  const { jobId } = await runResearch(page, { dataset: COMMITTED_CANDLE_CSV, feeBps: "12", from: "3600000", to: "14400000" });
  await waitForResearchResult(page);
  await expect(page.getByTestId("research-export-window-range")).toHaveText(
    "Exact window (UTC): first bar opens 1970-01-01 01:00, last bar opens 1970-01-01 04:00.",
  );
  const shown = JSON.parse((await page.getByTestId("research-export").textContent()) ?? "null");

  const pending = page.waitForEvent("download");
  await page.getByTestId("research-export-window").click();
  const saved = await pending;

  expect(await saved.failure()).toBeNull();
  expect(saved.suggestedFilename()).toBe(`research-window-${jobId}.json`);
  expect(JSON.parse(readFileSync(await saved.path(), "utf8"))).toEqual({
    ...shown.legacy_receipt, export_schema: "krellbot.research-window.v1", from_ms: 3600000, to_ms: 14400000,
  });
  await expect(page.getByTestId("research-export-window-status")).toHaveText("Export complete");
  journey.assertGuards();
});
