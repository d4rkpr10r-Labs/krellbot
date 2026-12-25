/**
 * Inspect bar and fills on a saved spot backtest (ADR 1129; docs/backtest.md,
 * "Inspect one bar"; docs/design-system.md, KRELL-SIGNAL-20261010).
 *
 * The seed is the engine's 24 synthetic hourly ETH bars from 2026-03-02
 * 00:00 UTC, backtested once (tests.test_synchronized_modes._with_backtest),
 * as research-visuals.spec.ts seeds them: a buy is recorded on bar 5 and a
 * stop sale on bar 11. At 1440 px by keyboard and at 390 px by touch, each
 * selected bar's panel starts closed and empty, then reads the bar's UTC
 * start, open and close and the fill's served digits with units, with no
 * hover, no second fills request and no sideways scroll. Synthetic backtest
 * figures, never market performance. Every wait is an auto-waiting assertion.
 */
import type { CDPSession, Locator } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

const NAME = "Inspect bar and fills";
const BARS = [
  {
    stamp: "1772427600000", utc: "2026-03-02T05:00:00.000Z", open: "3050.04 USD", close: "3156.79 USD",
    side: "buy", qty: "1.06858924 ETH", price: "3051.5650200 USD", fee: "39.1304345463886176 USD", rounded: "fee 39.13",
  },
  {
    stamp: "1772449200000", utc: "2026-03-02T11:00:00.000Z", open: "2653.73 USD", close: "2613.92 USD",
    side: "sell · stop", qty: "1.06858924 ETH", price: "2652.4031350 USD", fee: "34.0119534024392088 USD", rounded: "fee 34.01",
  },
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

for (const width of [1440, 390]) {
  const by = width === 390 ? "touch" : "keyboard";
  test(`at ${width} px a saved backtest's selected bar opens its exact values and fills by ${by}`, async ({ journey }) => {
    const { page, workstation } = journey;
    const seed = runGuardedCli(["-c", [
      "import os",
      "from pathlib import Path",
      "from tests.test_synchronized_modes import _with_backtest",
      "print(_with_backtest(Path(os.environ['KRELLBOT_HOME']))[3])",
    ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(seed.status, seed.stderr).toBe(0);
    const id = seed.stdout.trim().split("\n").at(-1)!;
    await workstation.restartSameHome();

    const fillReads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path.endsWith("/fills")) fillReads.push(path);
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
    const toggle = detail.getByRole("button", { name: NAME, exact: true });
    const region = detail.getByRole("region", { name: NAME, exact: true });
    const term = (label: string) => region.locator(`dt:text-is("${label}") + dd`);

    for (const bar of BARS) {
      const row = trace.getByRole("button", { name: bar.stamp, exact: true });
      await press(row);
      await expect(detail).toHaveAttribute("data-bar-ts", bar.stamp);
      // The summary above rounds the fee; the fills read has settled.
      await expect(detail.getByTestId("research-bar-fill")).toContainText(bar.rounded);
      // Each bar starts closed, with nothing formatted until asked.
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      await expect(detail.locator(".kbot-research__inspect dd")).toHaveCount(0);
      if (!touch) await expect(row).toBeFocused();
      expect((await toggle.boundingBox())!.height).toBeGreaterThanOrEqual(44);

      await press(toggle);
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      if (!touch) await expect(toggle).toBeFocused();
      await expect(region.locator("time")).toHaveText(bar.utc);
      await expect(term("Open")).toHaveText(bar.open);
      await expect(term("Close")).toHaveText(bar.close);
      await expect(region.getByText("Simulated fill 1", { exact: true })).toBeVisible();
      await expect(term("Simulated fill 1")).toHaveText(bar.side);
      await expect(term("Quantity")).toHaveText([bar.qty]);
      await expect(term("Fill price")).toHaveText([bar.price]);
      await expect(term("Fee")).toHaveText([bar.fee]);
      await expect(term("Fee")).toBeVisible();
    }
    // The second bar's panel holds its own fill only.
    await expect(region.getByText(BARS[0].fee, { exact: true })).toHaveCount(0);

    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    expect(fillReads).toEqual([`/api/v1/jobs/${id}/fills`]);
    expect(journey.guards.network.pageErrors).toEqual([]);
    journey.assertGuards();
  });
}
