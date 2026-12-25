import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import {
  clickNav, saveJson, validateRevision, runResearch, waitForResearchResult, SMA_CROSS_FIXTURE_JSON,
} from "../journeys/helpers/journey-steps";

test("a stored simulation reproduces all three diagnostics at the same seed", async ({ journey }) => {
  const { page, workstation } = journey;
  const dataset = join(workstation.homeDir, "data", "study.csv");
  const prices = [10, 8, 11, 13, 10, 9, 11, 12];
  const rows = Array.from({ length: 72 }, (_, i) => {
    const p = prices[i % prices.length];
    return [i * 3600000, p, p + 1, p - 1, p + i % 2, 100].join(",");
  });
  writeFileSync(dataset, ["ts_ms,open,high,low,close,volume", ...rows, ""].join("\n"));
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await saveJson(page, SMA_CROSS_FIXTURE_JSON);
  await validateRevision(page, "validated");
  await clickNav(page, "Research");
  const { jobId } = await runResearch(page, { dataset, feeBps: "10", from: "0", to: String(71 * 3600000) });
  await waitForResearchResult(page);
  const raw = await page.getByTestId("research-export").textContent();
  await page.getByText("Seeded backtest study", { exact: true }).click();
  const seed = page.getByLabel("Study seed");
  await seed.fill("123");
  const run = page.getByRole("button", { name: "Run study", exact: true });
  async function sample() {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith("/jobs/" + jobId + "/statistics/123")),
      run.click(),
    ]);
    expect(response.status()).toBe(200);
    const study = await response.json();
    expect(study.trade_count).toBeGreaterThanOrEqual(2);
    await expect(page.getByText("Monte Carlo drawdown", { exact: false })).toBeVisible();
    await expect(page.getByText(/Bootstrap 95% interval/)).toBeVisible();
    await expect(page.getByText(/Rule significance, one-sided/)).toBeVisible();
    await expect(page.getByText(study.inputs_sha256, { exact: true })).toBeVisible();
    return study;
  }
  const first = await sample();
  await seed.fill("4294967296");
  await expect(run).toBeDisabled();
  await expect(page.getByText(first.inputs_sha256, { exact: true })).toHaveCount(0);
  await seed.fill("123");
  expect(await sample()).toEqual(first);
  expect(await page.getByTestId("research-export").textContent()).toEqual(raw);
  journey.assertGuards();
});
