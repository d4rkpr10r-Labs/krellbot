import { appendFileSync, readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { formatPrice } from "../src/components/format/decimalFormat";
import { REPO_ROOT, createSharedCommandLog, spawnGuardedPython, venvPython } from "./journey-harness/spawn-layer";
import { test, expect, type Page, type Response } from "@playwright/test";
import {
  startWorkstationForSpec,
  stopWorkstationForSpec,
  type WorkstationHandle,
} from "./workstation-harness";
import {
  clickNav,
  seedDismissedFirstRunWizard,
  skipFirstRunWizard,
} from "../journeys/helpers/journey-steps";

/**
 * NS20 100k-rows spec.
 *
 * The trace panel renders one button per bar today; a 100000-row
 * backtest proves the new windowed list does NOT mount 100000 buttons
 * and that scrolling works.
 *
 * M2-CE: the spec also enforces the console guard — every console
 * error and every response with status >= 400 must be empty, and the
 * result-route (``/api/v1/jobs/{id}/result``) must be requested
 * exactly once per completed run.
 *
 *  1. Validate a pack and run research on ``rows100k.csv``.
 *  2. Wait for ``research-result`` (auto-fetched by ``pollForResult``).
 *  3. Assert ``research-trace-count`` shows ``100000``; the number
 *     of mounted trace buttons is < 500.
 *  4. Scroll ``research-trace-scroll`` to the bottom and assert a
 *     button whose label is the last bar becomes visible; the first
 *     bar's button is no longer mounted.
 *  5. Scroll to the middle and assert a middle bar is visible.
 *  6. Click one and assert ``research-bar-detail`` appears.
 *  7. Record timings and the console guard summary for the report.
 */

function isResultRoute(pathname: string): boolean {
  return /^\/api\/v1\/jobs\/[^/]+\/result\/?$/.test(pathname);
}

type ConsoleGuard = {
  errors: string[];
  badResponses: { method: string; path: string; status: number }[];
  resultRouteRequests: { method: string; path: string }[];
};

function attachConsoleGuard(page: Page): ConsoleGuard {
  const guard: ConsoleGuard = {
    errors: [],
    badResponses: [],
    resultRouteRequests: [],
  };
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      guard.errors.push(msg.text());
      console.log(`[ns20-100k-console] error: ${msg.text()}`);
    } else {
      console.log(`[ns20-100k-console] ${msg.type()}: ${msg.text()}`);
    }
  });
  page.on("pageerror", (err) => {
    guard.errors.push(err.message);
    console.log(`[ns20-100k-pageerror] ${err.message}`);
  });
  page.on("response", (response: Response) => {
    const status = response.status();
    const req = response.request();
    const method = req.method();
    const url = new URL(response.url());
    const path = url.pathname;
    if (isResultRoute(path)) {
      guard.resultRouteRequests.push({ method, path });
    }
    if (status >= 400) {
      guard.badResponses.push({ method, path, status });
      console.log(`[ns20-100k-bad-response] ${method} ${path} ${status}`);
    }
  });
  return guard;
}

const bench = process.env.KRELLBOT_BENCH_RESULTS;
const barLabel = (index: number) => String(1_700_000_000_000 + 3_600_000 * index);
const middleLabel = barLabel(50_000);
const middleClose = "69.6489";

test("100000-row inspection renders and scrolls", async ({ page, browser }, info) => {
  test.setTimeout(bench ? 420_000 : 180_000);
  if (bench) await page.addInitScript(() => {
    // Keep the native parser. The resource's responseEnd excludes transfer
    // from the reported parsing interval, even if json() began before it.
    const nativeJson = Response.prototype.json;
    document.addEventListener("click", (event) => {
      if ((event.target as Element).closest('[data-testid="research-run"]')) {
        performance.mark("bench-click");
      }
    }, true);
    Response.prototype.json = async function () {
      const result = await nativeJson.call(this);
      if (/\/api\/v1\/jobs\/[^/]+\/result$/.test(this.url)) {
        performance.mark("bench-parsed");
        const observer = new MutationObserver(() => {
          const total = document.querySelector('[data-testid="research-result-total-return-pct"]');
          if (!total?.textContent?.trim() || !total.getClientRects().length) return;
          performance.mark("bench-visible");
          observer.disconnect();
        });
        observer.observe(document, { childList:true, subtree:true });
      }
      return result;
    };
  });
  const guard = attachConsoleGuard(page);
  const baseURL = workstation!.baseURL.replace(/\/$/, "");
  await seedDismissedFirstRunWizard(page);
  await page.goto(baseURL + "/");
  await expect(page.locator('meta[name="krellbot-bootstrap"]')).toHaveCount(0, {
    timeout: 5_000,
  });
  await skipFirstRunWizard(page);
  await page.waitForFunction(
    () => {
      const root = document.querySelector('[data-testid="kbot-shell"]');
      return root?.getAttribute("data-bootstrap-done") === "1";
    },
    undefined,
    { timeout: 15_000 },
  );

  // Save + validate the same fixture pack.
  await page.getByRole("button", { name: "Strategies" }).click();
  await page.getByTestId("editor-technical-section").locator("summary").click();
  await page.getByLabel(/raw json/i).fill(
    JSON.stringify({
      schema_version: 1,
      id: "ns20-100k",
      version: "1.0.0",
      label: "NS20 100k",
      author: "ns20-100k",
      timeframe: "1h",
      indicators: { sma2: { fn: "sma", src: "close", len: 2 } },
      entry: ["close", "crosses_above", "sma2"],
      exit: ["close", "crosses_below", "sma2"],
      risk: { max_account_pct: 100, stop: { type: "pct", pct: 50 } },
      markets: [{ venue: "kraken", pair: "SUIUSD" }],
    }),
  );
  await page.getByRole("button", { name: /^save$/i }).click();
  await page.getByRole("button", { name: /^validate$/i }).click();
  await expect(page.getByTestId("editor-revision-id")).toContainText(/validated/i);

  // Run the 100k backtest.
  const rowsCsv = process.env.KRELLBOT_E2E_ROWS_CSV;
  if (!rowsCsv) {
    throw new Error("KRELLBOT_E2E_ROWS_CSV was not set by global-setup");
  }
  // Identity of the selected bar in the seeded CSV. Its close occurs once,
  // so an old panel cannot stand in for the selected bar's detail.
  const rows = readFileSync(rowsCsv, "utf8").trim().split("\n").slice(1);
  expect(rows[50_000].split(",")[0]).toBe(middleLabel);
  expect(rows.filter(row => row.split(",")[4] === middleClose)).toHaveLength(1);
  expect(rows[50_000].split(",")[4]).toBe(middleClose);
  await clickNav(page, "Research");
  await page.getByLabel(/dataset path/i).fill(rowsCsv);
  await page.getByLabel(/fee basis points/i).fill("10");
  await page.getByLabel(/^from$/i).fill("0");
  await page.getByLabel(/^to$/i).fill("9999999999999");
  await inspect(page, guard, "cold", info.repeatEachIndex, browser.version());
  if (bench) {
    guard.resultRouteRequests.length = 0;
    await inspect(page, guard, "warm", info.repeatEachIndex, browser.version());
    const probes = process.env.KRELLBOT_HISTORY_PROBES;
    if (probes) {
      // This separate diagnostic begins after the standard pair is finished.
      const scroll = page.getByTestId("research-trace-scroll");
      const detail = page.getByTestId("research-bar-detail");
      const displayed = detail.locator(".kbot-research__bar-close");
      for (let index = 1000; index < 100000; index += 3300) {
        const fields = rows[index].split(",");
        const stamp = barLabel(index);
        expect(fields[0]).toBe(stamp);
        const expected = formatPrice(String(Number(fields[4])));
        expect(expected).toBeTruthy();
        await scroll.evaluate((node, row) => {
          node.scrollTop = node.scrollHeight * row / 100000 - node.clientHeight / 2;
        }, index);
        const target = scroll.getByRole("button", { name: stamp, exact: true });
        await expect(target).toBeVisible();
        const mounted = await scroll.locator("button").count();
        expect(mounted).toBeLessThan(500);
        const begin = Date.now();
        await target.click();
        await expect(target).toHaveAttribute("aria-pressed", "true");
        await expect(detail).toBeVisible();
        await expect(detail).toHaveAttribute("data-bar-ts", stamp);
        await expect(displayed).toHaveText("close: " + expected);
        const detail_ms = Date.now() - begin;
        appendFileSync(probes, JSON.stringify({
          index, detail_ms, mounted, expected, bar_ts: await detail.getAttribute("data-bar-ts"),
          close: (await displayed.innerText()).replace(/^close: /, ""),
        }) + "\n");
      }
      expect(guard.errors).toEqual([]);
      expect(guard.badResponses).toEqual([]);
      expect(guard.resultRouteRequests).toHaveLength(1);
    }
  }
});

async function inspect(page: Page, guard: ConsoleGuard, state: string, pair: number, browser: string) {
  const runStart = Date.now();
  await page.getByTestId("research-run").click();
  const job = page.getByTestId("research-job-id");
  await expect(job).toBeVisible({ timeout: 60_000 });
  // pollForResult auto-fetches; skipping the manual Load result click
  // keeps the result-route count at exactly 1 per run.
  await expect(page.getByTestId("research-result")).toBeVisible({ timeout: 120_000 });
  const resultElapsed = Date.now() - runStart;
  console.log(`[ns20-100k-rows] run+result elapsed_ms=${resultElapsed}`);

  // Count check.
  await expect(page.getByTestId("research-trace-count")).toHaveText("100000");
  const mounted = await page.locator('[data-testid="research-trace-scroll"] button').count();
  expect(mounted).toBeLessThan(500);
  console.log(`[ns20-100k-rows] mounted buttons after run=${mounted}`);

  const scrollContainer = page.getByTestId("research-trace-scroll");
  // The first bar's button is mounted initially.
  const firstLabel = await page
    .locator('[data-testid="research-trace-scroll"] button')
    .first()
    .innerText();

  expect(firstLabel).toBe(barLabel(0));

  // Scroll to bottom.
  const scrollStart = Date.now();
  await scrollContainer.evaluate((el) => {
    const node = el as HTMLElement;
    node.scrollTop = node.scrollHeight;
  });
  // Wait for the windowed list to settle.
  await page.waitForFunction(
    () => {
      const el = document.querySelector('[data-testid="research-trace-scroll"]') as HTMLElement | null;
      if (!el) return false;
      return el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
    },
    undefined,
    { timeout: 10_000 },
  );
  // Last bar visible.
  const lastButton = page.locator('[data-testid="research-trace-scroll"] button').last();
  await expect(lastButton).toBeVisible({ timeout: 10_000 });
  await expect(lastButton).toHaveText(barLabel(99_999));
  const lastLabel = (await lastButton.innerText()).trim();
  expect(lastLabel).not.toBe(firstLabel);

  // First bar's button is no longer mounted (or no longer visible).
  const firstStillVisible = await page
    .locator('[data-testid="research-trace-scroll"] button', { hasText: firstLabel })
    .first()
    .isVisible()
    .catch(() => false);
  expect(firstStillVisible).toBe(false);
  const bottomElapsed = Date.now() - scrollStart;
  console.log(`[ns20-100k-rows] bottom elapsed_ms=${bottomElapsed}`);

  // Scroll to middle.
  const middleStart = Date.now();
  await scrollContainer.evaluate((el) => {
    const node = el as HTMLElement;
    node.scrollTop = node.scrollHeight / 2;
  });
  const middleButton = scrollContainer.getByRole("button", { name: middleLabel, exact: true });
  await expect(middleButton).toBeVisible({ timeout: 10_000 });
  const middleElapsed = Date.now() - middleStart;
  console.log(`[ns20-100k-rows] middle elapsed_ms=${middleElapsed}`);

  const detailStart = Date.now();
  await middleButton.click();
  await expect(middleButton).toHaveAttribute("aria-pressed", "true");
  const detail = page.getByTestId("research-bar-detail");
  await expect(detail).toBeVisible();
  await expect(detail.locator(".kbot-research__bar-close")).toHaveText(`close: ${middleClose}`);
  const detailElapsed = Date.now() - detailStart;
  console.log(`[ns20-100k-rows] detail elapsed_ms=${detailElapsed}`);

  // Console guard: zero errors, zero >=400 responses, exactly one
  // result-route request per completed run.
  expect(guard.errors).toEqual([]);
  expect(guard.badResponses).toEqual([]);
  expect(guard.resultRouteRequests).toHaveLength(1);
  console.log(
    `[ns20-100k-guard] errors=${guard.errors.length} ` +
      `badResponses=${guard.badResponses.length} ` +
      `resultRouteRequests=${guard.resultRouteRequests.length}`,
  );
  if (bench) {
    const browser_marks = await page.evaluate((path) => {
      const latest = (name: string) => performance.getEntriesByName(name, "mark").at(-1)!.startTime;
      const resource = performance.getEntriesByName(location.origin + path, "resource").at(-1) as PerformanceResourceTiming;
      return {
        click: latest("bench-click"), received: resource.responseEnd,
        parsed: latest("bench-parsed"), visible: latest("bench-visible"),
      };
    }, guard.resultRouteRequests[0].path);
    const record = {
      browser_marks,
      pair, state, browser, node: process.version,
      selected_bar_ts: await middleButton.innerText(),
      detail_close: (await detail.locator(".kbot-research__bar-close").innerText()).replace(/^close: /, ""),
      job: guard.resultRouteRequests[0].path.split("/")[4],
      run_ms: resultElapsed, bottom_ms: bottomElapsed, middle_ms: middleElapsed, detail_ms: detailElapsed,
    };
    const result = execFileSync(venvPython(), ["-m", "bench.runner", "capture", workstation!.homeDir, JSON.stringify(record)],
      {cwd: REPO_ROOT});
    appendFileSync(bench, result);
  }
}

let workstation: WorkstationHandle | null = null;

test.beforeAll(async () => {
  workstation = await startWorkstationForSpec(bench ? {
    spawnProcess: (home, port, dist) => spawnGuardedPython(
      ["-m", "bench.workstation", "workstation", "--port", String(port), "--dist", dist],
      { home, commandLog: createSharedCommandLog(home) },
    ),
  } : {});
});

test.afterAll(async () => {
  if (workstation) {
    await stopWorkstationForSpec(workstation);
    workstation = null;
  }
});