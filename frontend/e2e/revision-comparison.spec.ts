/**
 * Saved revisions side by side (V-09, ADR 0809; docs/design-system.md,
 * KRELL-SIGNAL-20261010).
 *
 * The seed saves five revisions of one synthetic strategy, each with other
 * settings, and backtests each once on the same six synthetic hourly bars
 * (tests.test_revision_comparison._Bench.seed). Every figure of the open
 * result differs from another column's, so a column showing another
 * revision's figures fails. Synthetic backtest figures, never market
 * performance.
 *
 * At 1440 and at 390 px, after a restart, the comparison is read only when
 * asked and puts all five revisions in one table with the served digits,
 * each column named by its saved time and where it differs from the open
 * result; a column hides and shows from the keyboard; and the page never
 * scrolls sideways (at 320 px too): the table scrolls inside its own frame,
 * by keyboard too. Every wait is an auto-waiting assertion.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

type Column = {
  job_id: string;
  revision_id: string;
  saved_at: string;
  total_return_pct: string;
  max_drawdown_pct: string;
  exposure_pct: string;
  trade_count: number;
  differences: Array<{ path: string }>;
};
type ComparisonBody = { job_id: string; columns: Column[]; left_out: unknown[]; unlisted: number };

const FIGURES: Array<[string, (column: Column) => string]> = [
  ["Total return (%)", (column) => column.total_return_pct],
  ["Max drawdown (%)", (column) => column.max_drawdown_pct],
  ["Time in market (%)", (column) => column.exposure_pct],
  ["Trades", (column) => String(column.trade_count)],
];

async function sidewaysOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

async function height(control: Locator): Promise<number> {
  return (await control.boundingBox())!.height;
}

for (const width of [1440, 390]) {
  test(`at ${width} px five saved revisions of a stored backtest sit side by side in one view`, async ({ journey }) => {
    const { page, workstation } = journey;
    const seed = runGuardedCli(["-c", [
      "import os",
      "from pathlib import Path",
      "from tests.test_revision_comparison import _Bench",
      "print(_Bench(Path(os.environ['KRELLBOT_HOME'])).seed()[0][0])",
    ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(seed.status, seed.stderr).toBe(0);
    const id = seed.stdout.trim().split("\n").at(-1)!;
    await workstation.restartSameHome();

    const reads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path.endsWith("/revision-comparison")) reads.push(path);
    });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await page.getByRole("button", { name: "Jobs", exact: true }).click();
    const row = page.getByTestId("job-row").filter({ hasText: id });
    await expect(row).toContainText("succeeded");
    await row.focus();
    await page.keyboard.press("Enter");
    await waitForResearchResult(page);

    // Nothing is read until asked.
    const section = page.getByTestId("research-revision-comparison");
    await expect(section.getByRole("heading", { name: "Saved revisions side by side" })).toBeVisible();
    await expect(section).toContainText("not market performance");
    expect(reads).toEqual([]);

    const compare = section.getByRole("button", { name: "Compare saved revisions" });
    expect(await height(compare)).toBeGreaterThanOrEqual(44);
    await compare.focus();
    const [answer] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === `/api/v1/jobs/${id}/revision-comparison`),
      page.keyboard.press("Enter"),
    ]);
    expect(answer.status()).toBe(200);
    expect(answer.headers()["cache-control"]).toBe("no-store");
    const body = (await answer.json()) as ComparisonBody;
    expect(body.job_id).toBe(id);
    expect(body.columns).toHaveLength(5);
    expect(body.columns[0].job_id).toBe(id);
    expect([body.left_out, body.unlisted]).toEqual([[], 0]);
    expect(reads).toEqual([`/api/v1/jobs/${id}/revision-comparison`]);

    // Five revisions in one table, in the served order, every digit as served.
    await expect(section.getByTestId("research-revision-comparison-status")).toHaveText(
      "5 saved revisions side by side.",
    );
    const table = section.getByTestId("research-revision-comparison-table");
    await expect(section.getByRole("table", { name: "5 revisions shown of 5" })).toBeVisible();
    const headers = table.getByRole("columnheader");
    await expect(headers).toHaveCount(6);
    for (const [index, column] of body.columns.entries()) {
      await expect(headers.nth(index + 1)).toContainText(column.revision_id.slice(0, 12));
    }
    await expect(headers.nth(1)).toContainText("This result");
    const cellsOf = (label: string) =>
      table
        .locator("tbody tr")
        .filter({ has: page.getByRole("rowheader", { name: label, exact: true }) })
        .getByRole("cell");
    for (const [label, value] of FIGURES) {
      await expect(cellsOf(label)).toHaveText(body.columns.map(value));
      // Each column's own figures: the open result's differ from another column's.
      expect(new Set(body.columns.map(value)).size, label).toBeGreaterThan(1);
    }
    // Each column is named by when its revision was saved and where it differs from the open result.
    for (const [index, column] of body.columns.entries()) {
      await expect(headers.nth(index + 1)).toContainText(`saved ${column.saved_at.slice(0, 10)}`);
      if (index > 0) {
        expect(column.differences.length).toBeGreaterThan(0);
        await expect(cellsOf("Differs from this result in").nth(index)).toContainText(column.differences[0].path);
      }
    }

    // A column hides and shows from the keyboard; this result always shows.
    const last = body.columns[4].revision_id.slice(0, 12);
    const choice = section.getByRole("checkbox", { name: `Revision ${last}` });
    expect(await height(section.locator("label", { hasText: last }))).toBeGreaterThanOrEqual(width <= 640 ? 44 : 36);
    await choice.focus();
    await page.keyboard.press("Space");
    await expect(section.getByRole("table", { name: "4 revisions shown of 5" })).toBeVisible();
    await expect(headers).toHaveCount(5);
    await expect(table).not.toContainText(last);
    await page.keyboard.press("Space");
    await expect(section.getByRole("table", { name: "5 revisions shown of 5" })).toBeVisible();

    // The page never scrolls sideways; the table does, inside its own frame.
    const frame = section.getByRole("region", { name: "Revision comparison table, scrolls sideways" });
    await expect.poll(() => sidewaysOverflow(page)).toBeLessThanOrEqual(0);
    if (width > 640) {
      // On a desktop all five columns are in view at once.
      expect(await frame.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
    }
    if (width <= 640) {
      expect(await frame.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeGreaterThan(1);
      await frame.focus();
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => frame.evaluate((node) => node.scrollLeft)).toBeGreaterThan(0);
      await page.setViewportSize({ width: 320, height: 900 });
      await expect.poll(() => sidewaysOverflow(page)).toBeLessThanOrEqual(0);
      await expect(section.getByRole("table", { name: "5 revisions shown of 5" })).toBeVisible();
    }
    journey.assertGuards();
  });
}
