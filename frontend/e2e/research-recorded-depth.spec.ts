/**
 * Check a Research fill against recorded depth (M-03b; ADR 0715;
 * docs/backtest.md, "Check a Research fill against recorded depth";
 * docs/design-system.md, KRELL-SIGNAL-20261010).
 *
 * The seed is the engine's 24 synthetic hourly ETH bars from 2026-03-02
 * 00:00 UTC, backtested once on Coinbase ETH-USD as research-bar-inspection
 * seeds them (a buy on bar 5, a stop sale on bar 11), plus one synthetic
 * Coinbase book recorded 2 s before bar 5 opened, parsed by the recorder
 * with the exchange read replaced so nothing leaves the machine. At 1440 px
 * by keyboard and at 390 and 320 px by touch, the buy's check reads nothing
 * until asked, then shows the served figures; the stop's says unknown at
 * once and reads nothing. Synthetic figures, never market performance.
 * Every wait is an auto-waiting assertion.
 */
import type { CDPSession, Locator } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

const BUY = "1772427600000";
const STOP = "1772449200000";
const SEED = [
  "import json, os",
  "from pathlib import Path",
  "from krellbot.application.observation_store import ObservationStore",
  "from krellbot.data import spot_books",
  "from tests.test_synchronized_modes import _with_backtest",
  "home = Path(os.environ['KRELLBOT_HOME'])",
  "job = _with_backtest(home)[3]",
  "wire = {'bids': [['3049.90', '2', 1]], 'asks': [['3050.10', '0.5', 1], ['3050.50', '0.25', 1]], 'sequence': 1001}",
  "spot_books._fetch = lambda *_: json.dumps(wire).encode()",
  "sample = spot_books.observe('coinbase', 'ETH-USD')",
  "assert sample['status'] == 'observed', sample",
  `at = ${BUY} - 2000`,
  "assert ObservationStore(home).append('spot-coinbase', 'ETH-USD', sample={**sample, 'observed_ms': at}, gap=None,",
  "    observed_ms=at, next_due_ms=at + 15000, expires_ms=None, rules_digest=None)",
  "print(job)",
].join("\n");
const SERVED: Array<[string, string]> = [
  ["Market", "Coinbase · ETH/USD"],
  ["Order checked", "Buy 1.06858924 ETH, filled in the backtest at 3051.5650200 USD"],
  ["Book used", "Recorded 2026-03-02 04:59:58.000 UTC, 2000 ms before the open"],
  ["Would fill", "0.75000000 ETH"],
  ["Would not fill", "0.31858924 ETH, because the recorded levels ran out, and deeper liquidity is unknown"],
  ["Cost at book prices", "2287.6750 USD"],
  ["Fee", "27.4521 USD, at the run's 120 bps"],
  ["Unused volume", "0 ETH left on the asks"],
];

/** A native Chromium tap at the control's centre, kept inside the journey's guarded context. */
async function tap(touch: CDPSession, control: Locator): Promise<void> {
  await control.scrollIntoViewIfNeeded();
  const box = await control.boundingBox();
  if (!box) throw new Error("nothing to tap");
  const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await touch.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [point] });
  await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

for (const width of [1440, 390, 320]) {
  const by = width === 1440 ? "keyboard" : "touch";
  test(`at ${width} px a saved backtest's opening fill is checked against the book recorded at its open by ${by}`, async ({ journey }) => {
    const { page, workstation } = journey;
    const seed = runGuardedCli(["-c", SEED], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(seed.status, seed.stderr).toBe(0);
    const id = seed.stdout.trim().split("\n").at(-1)!;
    await workstation.restartSameHome();

    const depthReads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path.includes("/recorded-depth/")) depthReads.push(path);
    });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await page.getByRole("button", { name: "Jobs", exact: true }).click();
    const job = page.getByTestId("job-row").filter({ hasText: id });
    await expect(job).toContainText("succeeded");
    await job.focus();
    await page.keyboard.press("Enter");
    await waitForResearchResult(page);

    const touch = by === "touch" ? await page.context().newCDPSession(page) : null;
    await touch?.send("Emulation.setTouchEmulationEnabled", { enabled: true });
    const press = async (control: Locator): Promise<void> => {
      if (touch) {
        await tap(touch, control);
      } else {
        await control.focus();
        await page.keyboard.press("Enter");
      }
    };
    const trace = page.getByTestId("research-trace-scroll");
    const detail = page.getByTestId("research-bar-detail");
    const section = detail.getByTestId("research-recorded-depth");
    const status = section.getByRole("status");
    const term = (label: string) => section.locator(`dt:text-is("${label}") + dd`);

    await press(trace.getByRole("button", { name: BUY, exact: true }));
    await expect(detail).toHaveAttribute("data-bar-ts", BUY);
    await expect(detail.getByTestId("research-bar-fill")).toContainText("fee 39.13");
    await expect(section).toContainText("One isolated order against one recorded book, not evidence of a real fill.");
    const check = section.getByRole("button", { name: "Check recorded depth", exact: true });
    expect((await check.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    expect(depthReads).toEqual([]);

    await press(check);
    await expect(status).toHaveText("The recorded book could have filled only part of this order.");
    for (const [label, text] of SERVED) {
      await expect(term(label)).toHaveText(text);
    }
    const again = section.getByRole("button", { name: "Check again", exact: true });
    if (!touch) await expect(again).toBeFocused();
    expect(depthReads).toEqual([`/api/v1/jobs/${id}/recorded-depth/${BUY}`]);
    for (const value of await section.locator("dd").all()) {
      const box = (await value.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(width);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

    // A stop's time inside its bar is unknown: unknown at once, with nothing to press and nothing read.
    await press(trace.getByRole("button", { name: STOP, exact: true }));
    await expect(detail).toHaveAttribute("data-bar-ts", STOP);
    await expect(status).toHaveText(
      "Unknown. This bar's first fill is a stop. The candle does not say when inside the bar the stop fired, so " +
        "no book can be matched to it.",
    );
    await expect(section.getByRole("button")).toHaveCount(0);
    expect(depthReads).toHaveLength(1);
    expect(journey.guards.network.pageErrors).toEqual([]);
    journey.assertGuards();
  });
}
