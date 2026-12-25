/**
 * Research price chart at phone width (docs/design-system.md,
 * KRELL-SIGNAL-20261010; ADR 0812).
 *
 * A real local backtest of 3,000 hourly bars signals on most turns of an
 * eight-bar cycle, so markers and simulated fill legs share pixels. At
 * 390 px with reduced motion, the chart's sliders work from the keyboard,
 * the Marker slider opens a trace row the list has not mounted, fill
 * squares carry the exact prices the fills route returned, and dense
 * markers share paths. Every wait is an auto-waiting assertion; no step
 * measures or sleeps on time.
 */
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import {
  clickNav, saveJson, validateRevision, runResearch, waitForResearchResult, SMA_CROSS_FIXTURE_JSON,
} from "../journeys/helpers/journey-steps";

const HOUR = 3_600_000;
const BARS = 3_000;
// Dense markers batch per four plot units (576 / 4 + 1 columns), by side
// and by signal, receipt, shared receipt, fill or stop fill.
const MAX_MARKER_PATHS = 145 * 2 * 5;

type Leg = { side: "buy" | "sell"; price: string; qty: string; fee: string; is_stop: boolean };

/** Set a native slider the way a pointer drag does, so React sees it. */
async function setSlider(slider: Locator, value: number): Promise<void> {
  await slider.evaluate((node: HTMLInputElement, next: string) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(node, next);
    node.dispatchEvent(new Event("input", { bubbles: true }));
  }, String(value));
}

test("at phone width the research chart zooms by keyboard, opens a marker's row and plots its simulated fills", async ({ journey }) => {
  const { page, workstation } = journey;
  // On these closes the SMA cross turns several times every eight bars.
  const dataset = join(workstation.homeDir, "data", "chart-markers.csv");
  const prices = [10, 8, 11, 13, 10, 9, 11, 12];
  const rows = Array.from({ length: BARS }, (_, i) => {
    const p = prices[i % prices.length];
    return [i * HOUR, p, p + 2, p - 1, p + (i % 2), 100].join(",");
  });
  writeFileSync(dataset, ["ts_ms,open,high,low,close,volume", ...rows, ""].join("\n"));
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await saveJson(page, SMA_CROSS_FIXTURE_JSON);
  await validateRevision(page, "validated");
  await clickNav(page, "Research");
  const { jobId } = await runResearch(page, { dataset, feeBps: "10", from: "0", to: String((BARS - 1) * HOUR) });
  await waitForResearchResult(page);
  await page.setViewportSize({ width: 390, height: 844 });

  const chart = page.getByTestId("research-price-with-trades");
  const start = chart.getByRole("slider", { name: "Start bar" });
  const end = chart.getByRole("slider", { name: "End bar" });
  const marker = chart.getByRole("slider", { name: "Marker" });
  const reset = chart.getByRole("button", { name: "Reset zoom" });
  const open = chart.getByRole("button", { name: /^Open bar \d+ · / });
  await expect(chart.getByText(`Bars 0–${BARS - 1}`)).toBeVisible();
  expect(await chart.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);

  // Native sliders move from the keyboard; the start never passes the end.
  await start.focus();
  await page.keyboard.press("End");
  await expect(chart.getByText(`Bars ${BARS - 1}–${BARS - 1}`)).toBeVisible();
  await page.keyboard.press("ArrowLeft");
  await expect(chart.getByText(`Bars ${BARS - 2}–${BARS - 1}`)).toBeVisible();
  await expect(page.getByTestId("research-result-context-zoom")).toHaveText(`${BARS - 2}–${BARS - 1}`);
  await reset.click();
  await expect(chart.getByText(`Bars 0–${BARS - 1}`)).toBeVisible();

  // The last marker's row is far below the mounted slice of the trace list.
  const list = page.getByTestId("research-trace-scroll");
  await marker.focus();
  await page.keyboard.press("End");
  const bar = Number(/^Open bar (\d+) · /.exec((await open.textContent()) ?? "")?.[1]);
  expect(bar).toBeGreaterThan(BARS - 9);
  const label = String(bar * HOUR);
  await expect(list.getByRole("button", { name: label, exact: true })).toHaveCount(0);
  const fillsRead = page.waitForResponse(r => new URL(r.url()).pathname === `/api/v1/jobs/${jobId}/fills`);
  await page.keyboard.press("Enter");
  await expect(marker).toBeFocused();
  await expect(list.getByRole("button", { name: label, exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("research-bar-detail")).toHaveAttribute("data-bar-ts", label);
  const response = await fillsRead;
  expect(response.status()).toBe(200);
  const fills = ((await response.json()) as { fills: Record<string, Leg[]> }).fills;
  const hide = chart.getByRole("button", { name: "Hide fill markers" });
  await expect(hide).toBeVisible();
  await expect(chart.locator('path[data-testid^="research-price-fill-"]').first()).toBeAttached();

  // Every touch target is at least 44 px tall.
  for (const control of [start, end, marker, reset, open, hide]) {
    expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }

  // Thousands of events, every one on the Marker slider, in far fewer paths.
  const events = Number(await marker.getAttribute("max")) + 1;
  const paths = await chart.locator("svg path").count();
  expect(events).toBeGreaterThan(BARS / 2);
  expect(paths).toBeLessThanOrEqual(MAX_MARKER_PATHS);
  expect(paths).toBeLessThan(events);

  // One filled bar alone in view: each square names its exact price.
  const [key, legs] = Object.entries(fills).find(([, entries]) => entries.length > 0)!;
  const index = Number(key) / HOUR;
  await setSlider(start, index);
  await setSlider(end, index);
  await expect(chart.getByText(`Bars ${index}–${index}`)).toBeVisible();
  await expect(chart.locator('path[data-testid^="research-price-fill-"] title')).toHaveText(legs.map(leg =>
    `Simulated ${leg.is_stop ? (leg.side === "buy" ? "stop buy" : "stop sale") : leg.side + " fill"} · ${leg.qty} at ${leg.price}`));
  expect(await chart.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  journey.assertGuards();
});
