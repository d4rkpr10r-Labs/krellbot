/**
 * Carry a checked Research fill into the depth, delay and queue study (M-04b; ADR 0717;
 * docs/backtest.md, "Vary depth, delay and queue for a checked fill"; docs/design-system.md,
 * KRELL-SIGNAL-20261010).
 *
 * The seed is research-recorded-depth's: the engine's 24 synthetic hourly ETH bars from 2026-03-02
 * 00:00 UTC, backtested once on Coinbase ETH-USD (a buy on bar 5 at the run's 120 bps), with synthetic
 * Coinbase books recorded 2 s before bar 5 opened and 13 s and 28 s after it, parsed by the recorder with
 * the exchange read replaced so nothing leaves the machine. At 1440 px by keyboard and at 390 and 320 px by
 * touch, the study opens under the compared check with that exact fill, book and fee, sends the fill as the
 * check stated it, and measures a 15 s delay from the bar's open, so the first eligible book is the one 28 s
 * after it. At 1440 px a half-typed delay survives a trip to Run and back, and a reload closes the study
 * with the selected bar. Synthetic figures, never market performance. Every wait is an auto-waiting
 * assertion, and every time is a fixed seed time.
 */
import type { CDPSession, Locator } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, waitForResearchResult } from "../journeys/helpers/journey-steps";

const BUY = "1772427600000";
const OPENER = "Vary depth, delay and queue for this fill";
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
  `for at in (${BUY} - 2000, ${BUY} + 13000, ${BUY} + 28000):`,
  "    assert ObservationStore(home).append('spot-coinbase', 'ETH-USD', sample={**sample, 'observed_ms': at},",
  "        gap=None, observed_ms=at, next_due_ms=at + 15000, expires_ms=None, rules_digest=None)",
  "print(job)",
].join("\n");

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
  test(`at ${width} px a checked Research fill is studied for depth and delay on its own book by ${by}`, async ({ journey }) => {
    const { page, workstation } = journey;
    const seed = runGuardedCli(["-c", SEED], { home: workstation.homeDir, commandLog: workstation.commandLog });
    expect(seed.status, seed.stderr).toBe(0);
    const id = seed.stdout.trim().split("\n").at(-1)!;
    await workstation.restartSameHome();

    const studies: Record<string, unknown>[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/paper/depth-fill") {
        studies.push(request.postDataJSON() as Record<string, unknown>);
      }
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
    const press = async (control: Locator, key = "Enter"): Promise<void> => {
      if (touch) {
        await tap(touch, control);
      } else {
        await control.focus();
        await page.keyboard.press(key);
      }
    };
    const detail = page.getByTestId("research-bar-detail");
    const section = detail.getByTestId("research-recorded-depth");
    await press(page.getByTestId("research-trace-scroll").getByRole("button", { name: BUY, exact: true }));
    await expect(detail).toHaveAttribute("data-bar-ts", BUY);
    await press(section.getByTestId("research-recorded-depth-check"));
    await expect(section.getByRole("status").first()).toHaveText(
      "The recorded book could have filled only part of this order.",
    );

    // Opened under the check: the fill, the book and the run's fee, none of them typed.
    const opener = section.getByText(OPENER, { exact: true });
    await press(opener);
    const fields = section.getByRole("group", { name: "Depth, delay and queue" });
    await expect(fields).toBeVisible();
    // The inner locator is read from each details element, so it cannot start at the panel.
    const study = section.locator("details").filter({ has: page.getByRole("group", { name: "Depth, delay and queue" }) });
    await expect(study).toContainText(
      `Buy 1.06858924, the backtest's first fill on this bar at 3051.5650200, in job ${id}. Book #1, recorded ` +
        "2,000 ms before the bar opened. Fee: the run's 120 bps.",
    );
    await expect(study.getByLabel("Base quantity")).toHaveCount(0);
    await press(fields.getByLabel("Compare depth and delay"), "Space");
    await expect(fields.getByLabel("Delay in milliseconds")).toHaveValue("15000");
    // The one button in the group, whatever it says while it runs.
    const simulate = fields.getByRole("button");
    await press(simulate);

    const table = study.getByRole("table", { name: "Depth and delay variants" });
    await expect(table.getByRole("row")).toHaveCount(5);
    const column = (index: number) => table.locator(`tbody tr > :nth-child(${index})`);
    await expect(column(2)).toHaveText(["None", "None", "15,000 ms", "15,000 ms"]);
    await expect(column(3)).toHaveText([/^#1 · /, /^#1 · /, /^#3 · /, /^#3 · /]);
    await expect(column(4)).toHaveText(["0 ms", "0 ms", "28,000 ms", "28,000 ms"]);
    await expect(column(5)).toHaveText(["0.50000000", "0.75000000", "0.50000000", "0.75000000"]);
    if (!touch) await expect(simulate).toBeFocused();
    expect(studies).toHaveLength(1);
    expect(studies[0]).toMatchObject({
      venue: "coinbase",
      pair: "ETH-USD",
      sequence: 1,
      side: "buy",
      quantity: "1.06858924",
      limit: null,
      sensitivity: { model: "recorded_latency_v1", delay_ms: 15000 },
      research: { job_id: id, bar_ts: Number(BUY) },
    });

    if (touch) {
      for (const control of [opener, fields.locator("label.kbot-paper-runs__check").first(), simulate]) {
        expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

    if (!touch) {
      // A half-typed delay survives a trip to Run and back, with the same bar selected.
      const delay = fields.getByLabel("Delay in milliseconds");
      await delay.focus();
      await page.keyboard.press("ControlOrMeta+A");
      await page.keyboard.type("20000");
      await clickNav(page, "Run");
      await expect(page).toHaveURL(/[?&]view=workstation(?:&|$)/);
      await page.goBack();
      await expect(page).toHaveURL(/[?&]view=research(?:&|$)/);
      await expect(detail).toHaveAttribute("data-bar-ts", BUY);
      await expect(fields.getByLabel("Delay in milliseconds")).toHaveValue("20000");
      // A reload closes the study with the selected bar: nothing claims to be open that is not.
      await page.reload();
      await journey.waitForSessionReady(page);
      await expect(page.getByText(OPENER, { exact: true })).toHaveCount(0);
      expect(studies).toHaveLength(1);
    }
    expect(journey.guards.network.pageErrors).toEqual([]);
    journey.assertGuards();
  });
}
