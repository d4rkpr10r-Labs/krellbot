/**
 * Research visuals on a stored backtest (ADR 0808 over ADR 0814;
 * docs/design-system.md, KRELL-SIGNAL-20261010).
 *
 * The seed is the engine's 24 synthetic hourly ETH bars from 2026-03-02
 * 00:00 UTC, catalogued and backtested once
 * (tests.test_synchronized_modes._with_backtest): two round trips, one a
 * stop exit and one a signal exit with no stop fill. Synthetic backtest
 * figures, never market performance.
 *
 * At 1440 and at 390 px with reduced motion, the per-bar equity is read
 * only when asked, its three lines zoom with the price chart's Start bar,
 * the inspector and the month table read the served digits, axis text is
 * 12 px on screen and never clipped (at 320 px too), month values stay on
 * one line, the month table's focus ring shows unfaded, the page never
 * scrolls sideways (the
 * month table does, by keyboard too, when its digits do not fit), buttons
 * are sized to their words on a wide screen, and the round-trip CSV holds
 * every served cell. Every
 * wait is an auto-waiting assertion; no step measures or sleeps on time.
 */
import { readFile } from "node:fs/promises";
import type { Locator, Page } from "@playwright/test";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

const BARS = 24;
const COLUMNS = [
  "entry_ts_ms", "exit_ts_ms", "bars_held", "qty", "entry_price", "exit_price", "entry_fee", "exit_fee",
  "fees", "exit_kind", "planned_stop", "stop_fill", "net_pnl", "return_pct", "mae_price", "mae_pct",
  "mfe_price", "mfe_pct",
];
const WHOLE = new Set(["entry_ts_ms", "exit_ts_ms", "bars_held"]);
const LINES = ["strategy", "benchmark", "drawdown"];

type EquityBody = {
  job_id: string;
  rows: Array<[number, string, string, string | null]>;
  months: Array<{ month: string; partial: boolean; gap: boolean; return_pct: string | null }>;
};

const pointsOf = (count: number): RegExp => new RegExp(`^\\S+(?: \\S+){${count - 1}}$`);

async function sidewaysOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

async function height(control: Locator): Promise<number> {
  return (await control.boundingBox())!.height;
}

/** A control's width against the width of its own words. */
async function widthAgainstWords(control: Locator): Promise<{ box: number; words: number }> {
  return control.evaluate((node) => {
    const words = document.createRange();
    words.selectNodeContents(node);
    return { box: node.getBoundingClientRect().width, words: words.getBoundingClientRect().width };
  });
}

type Box = { left: number; right: number; top: number; bottom: number; height: number };
type ChartText = { svg: Box; drawnWidth: number; ticks: Box[]; times: Box[]; fontPx: number[] };

/**
 * Every axis label of each per-bar chart as drawn on screen, a two-line
 * time label line by line, with each label's font size in screen pixels
 * (its CSS size times the drawing's scale).
 */
async function chartText(section: Locator): Promise<ChartText[]> {
  return section.locator(".kbot-timed-equity__svg").evaluateAll((svgs) => {
    const box = (node: Element) => {
      const { left, right, top, bottom, height } = node.getBoundingClientRect();
      return { left, right, top, bottom, height };
    };
    const lines = (label: Element) => (label.querySelector("tspan") ? [...label.querySelectorAll("tspan")] : [label]);
    return svgs.map((svg) => {
      const drawn = svg as SVGSVGElement;
      const scale = drawn.getBoundingClientRect().width / drawn.viewBox.baseVal.width;
      const labels = [...svg.querySelectorAll(".kbot-research__equity-curve-tick, .kbot-research__equity-curve-axis")];
      return {
        svg: box(svg),
        drawnWidth: drawn.viewBox.baseVal.width,
        ticks: [...svg.querySelectorAll(".kbot-research__equity-curve-tick")].map(box),
        times: [...svg.querySelectorAll(".kbot-research__equity-curve-axis")].flatMap((label) => lines(label).map(box)),
        fontPx: labels.map((label) => parseFloat(getComputedStyle(label).fontSize) * scale),
      };
    });
  });
}

/**
 * Axis text is drawn at 12 px on screen: readable on a phone, never larger
 * than the headings on a wide screen, and never clipped or overlapping.
 */
async function expectReadableAxes(section: Locator): Promise<void> {
  const charts = await chartText(section);
  expect(charts).toHaveLength(2);
  for (const chart of charts) {
    // Drawn at the width shown, so one unit is one pixel.
    expect(Math.abs(chart.drawnWidth - (chart.svg.right - chart.svg.left))).toBeLessThanOrEqual(1);
    for (const size of chart.fontPx) {
      expect(size).toBeCloseTo(12, 1);
    }
    // Round gridlines: three to six of them.
    expect(chart.ticks.length).toBeGreaterThanOrEqual(3);
    expect(chart.ticks.length).toBeLessThanOrEqual(6);
    // One line per time label, or date and time on two when one line would meet.
    expect([2, 4]).toContain(chart.times.length);
    for (const label of [...chart.ticks, ...chart.times]) {
      expect(label.height).toBeGreaterThanOrEqual(12);
      expect(label.height).toBeLessThanOrEqual(20);
      expect(label.left).toBeGreaterThanOrEqual(chart.svg.left - 1);
      expect(label.right).toBeLessThanOrEqual(chart.svg.right + 1);
      expect(label.top).toBeGreaterThanOrEqual(chart.svg.top - 1);
      expect(label.bottom).toBeLessThanOrEqual(chart.svg.bottom + 1);
    }
    const ticks = [...chart.ticks].sort((a, b) => a.top - b.top);
    for (let index = 1; index < ticks.length; index += 1) {
      expect(ticks[index].top).toBeGreaterThanOrEqual(ticks[index - 1].bottom);
    }
    // The first and last bar's times never meet: side by side, or the last a row pair lower.
    const [first, ...rest] = chart.times;
    const lastTime = rest[chart.times.length === 4 ? 1 : 0];
    expect(first.right <= lastTime.left || chart.times[1].bottom <= lastTime.top).toBe(true);
  }
}

/** Whether the per-bar charts have been redrawn at the width they are shown. */
async function drawnAtShownWidth(section: Locator): Promise<boolean> {
  return section.locator(".kbot-timed-equity__svg").evaluateAll((svgs) =>
    svgs.every((svg) => Math.abs(svg.getBoundingClientRect().width - (svg as SVGSVGElement).viewBox.baseVal.width) <= 1),
  );
}

type ValueFit = { text: string; lines: number; inside: boolean };

/**
 * Every month tile's value: how many lines it takes and whether it stays
 * inside its tile. With `widest`, each value is first set to that text (the
 * widest the docs promise) and put back afterwards.
 */
async function monthValueFit(section: Locator, widest?: string): Promise<ValueFit[]> {
  return section.locator(".kbot-timed-equity__month-value").evaluateAll((nodes, text) => nodes.map((node) => {
    const served = node.textContent ?? "";
    if (text !== undefined) node.textContent = text;
    const range = document.createRange();
    range.selectNodeContents(node);
    const lines = new Set([...range.getClientRects()].map((box) => Math.round(box.top))).size;
    const words = range.getBoundingClientRect();
    const tile = node.parentElement!.getBoundingClientRect();
    const fit = { text: node.textContent ?? "", lines, inside: words.left >= tile.left - 0.5 && words.right <= tile.right + 0.5 };
    node.textContent = served;
    return fit;
  }), widest);
}

async function expectMonthValuesOnOneLine(section: Locator): Promise<void> {
  for (const widest of [undefined, "+1234.56%", "-10.89%"]) {
    const fits = await monthValueFit(section, widest);
    expect(fits.length).toBeGreaterThan(0);
    for (const fit of fits) {
      expect(fit, `${fit.text} on one line inside its tile`).toEqual({ text: fit.text, lines: 1, inside: true });
    }
  }
}

function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

for (const width of [1440, 390]) {
  test(`at ${width} px a stored backtest draws per-bar equity on request and exports its exact round trips`, async ({ journey }) => {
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

    const equityReads: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.endsWith("/equity")) equityReads.push(new URL(request.url()).pathname);
    });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await page.getByRole("button", { name: "Jobs", exact: true }).click();
    const row = page.getByTestId("job-row").filter({ hasText: id });
    await expect(row).toContainText("succeeded");
    await row.focus();
    await page.keyboard.press("Enter");
    await waitForResearchResult(page);

    // Older and newer runs open the same way: nothing is read until asked.
    const section = page.getByTestId("research-timed-equity");
    await expect(section.getByRole("heading", { name: "Per-bar equity" })).toBeVisible();
    await expect(section).toContainText("not market performance");
    await expect(section).toContainText("times in UTC");
    expect(equityReads).toEqual([]);

    const show = section.getByRole("button", { name: "Show per-bar equity" });
    expect(await height(show)).toBeGreaterThanOrEqual(44);
    if (width > 640) {
      const fit = await widthAgainstWords(show);
      expect(fit.box).toBeLessThanOrEqual(fit.words + 64);
    }
    await show.focus();
    const [answer] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === `/api/v1/jobs/${id}/equity`),
      page.keyboard.press("Enter"),
    ]);
    expect(answer.status()).toBe(200);
    const body = (await answer.json()) as EquityBody;
    expect(body.job_id).toBe(id);
    expect(body.rows).toHaveLength(BARS);
    await expect(section.getByTestId("research-timed-equity-status")).toHaveText(`Per-bar equity of ${BARS} bars.`);
    // The button gives way to the charts; focus lands on the section heading, not the page top.
    await expect(section.getByRole("heading", { name: "Per-bar equity" })).toBeFocused();
    expect(equityReads).toEqual([`/api/v1/jobs/${id}/equity`]);
    for (const line of LINES) {
      await expect(section.getByTestId(`research-timed-equity-${line}`)).toHaveAttribute("points", pointsOf(BARS));
    }

    // The price chart's Start bar zooms all three lines to the same bars.
    const start = page.getByTestId("research-price-with-trades").getByRole("slider", { name: "Start bar" });
    await start.focus();
    await page.keyboard.press("ArrowRight");
    for (const line of LINES) {
      await expect(section.getByTestId(`research-timed-equity-${line}`)).toHaveAttribute("points", pointsOf(BARS - 1));
    }
    await expect(section.getByTestId("research-timed-equity-window")).toContainText(`Bars 1–${BARS - 1}`);

    // The inspector reads the served digits from the keyboard.
    const inspect = section.getByRole("slider", { name: "Inspect bar" });
    await inspect.focus();
    await page.keyboard.press("Home");
    const [, equity, held, drawdown] = body.rows[1];
    await expect(section.getByTestId("research-timed-equity-readout-strategy")).toHaveText(equity);
    await expect(section.getByTestId("research-timed-equity-readout-held")).toHaveText(held);
    await expect(section.getByTestId("research-timed-equity-readout-drawdown")).toHaveText(
      drawdown === null ? "none while equity has not been above 0" : `${drawdown}%`,
    );

    // Each month reads as text beside its tint, and every digit in the table.
    for (const month of body.months) {
      const tile = section.getByTestId("research-timed-equity-heatmap").locator(`[data-month="${month.month}"]`);
      await expect(tile).toContainText(month.return_pct === null ? "No return" : "%");
      if (month.partial) await expect(tile).toContainText("Part of the month");
    }
    // A tile's value never breaks inside its number, up to the widest the docs promise.
    await expectMonthValuesOnOneLine(section);
    await section.getByText("Monthly returns as a table, every digit").click();
    for (const month of body.months) {
      await expect(section.getByTestId(`research-timed-equity-month-${month.month}`)).toContainText(
        month.return_pct ?? "no return",
      );
    }
    // Digits that do not fit scroll sideways, by keyboard as by touch, and the cut side fades.
    const table = section.getByRole("region", { name: "Monthly returns table, scrolls sideways" });
    if (width <= 640) {
      expect(await table.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeGreaterThan(1);
      await expect(table).toHaveAttribute("data-fade", "end");
      await table.focus();
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => table.evaluate((node) => node.scrollLeft)).toBeGreaterThan(0);
      await expect(table).toHaveAttribute("data-fade", /^(start|both)$/);
    } else {
      await expect.poll(() => table.getAttribute("data-fade")).toBeNull();
    }
    // Reached by the keyboard, the region shows the design system's focus ring
    // (2px --focus-ring, 2px out) on its frame, which the fade does not mask,
    // and nothing around it clips the ring.
    await table.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    await expect(table).toBeFocused();
    const ring = await table.evaluate((node) => {
      const frame = node.parentElement!;
      const style = getComputedStyle(frame);
      const probe = document.createElement("span");
      probe.style.color = "var(--focus-ring)";
      frame.append(probe);
      const focusRing = getComputedStyle(probe).color;
      probe.remove();
      const box = frame.getBoundingClientRect();
      const reach = parseFloat(style.outlineOffset) + parseFloat(style.outlineWidth);
      let clipped = false;
      for (let up = frame.parentElement; up !== null; up = up.parentElement) {
        const around = getComputedStyle(up);
        if (around.overflowX !== "visible") {
          const edge = up.getBoundingClientRect();
          if (box.left - reach < edge.left - 0.5 || box.right + reach > edge.right + 0.5) clipped = true;
        }
      }
      return {
        keyboardFocus: node.matches(":focus-visible"),
        frame: frame.classList.contains("kbot-timed-equity__table-frame"),
        style: style.outlineStyle,
        width: style.outlineWidth,
        offset: style.outlineOffset,
        colourIsFocusRing: style.outlineColor === focusRing,
        frameMasked: style.maskImage !== "none",
        regionOutline: getComputedStyle(node).outlineStyle,
        clipped,
      };
    });
    expect(ring).toEqual({
      keyboardFocus: true,
      frame: true,
      style: "solid",
      width: "2px",
      offset: "2px",
      colourIsFocusRing: true,
      frameMasked: false,
      regionOutline: "none",
      clipped: false,
    });

    await expect.poll(() => drawnAtShownWidth(section)).toBe(true);
    await expectReadableAxes(section);
    if (width <= 640) {
      // The narrowest phone the workstation supports: still 12 px, still no sideways page scroll.
      await page.setViewportSize({ width: 320, height: 900 });
      await expect.poll(() => drawnAtShownWidth(section)).toBe(true);
      await expectReadableAxes(section);
      await expectMonthValuesOnOneLine(section);
      expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(1);
      await page.setViewportSize({ width, height: 900 });
      await expect.poll(() => drawnAtShownWidth(section)).toBe(true);
    }

    if (width <= 640) {
      expect(await height(inspect)).toBeGreaterThanOrEqual(44);
      expect(await height(start)).toBeGreaterThanOrEqual(44);
    }
    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(1);
    expect(await section.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
    // Reduced motion: nothing in the section animates.
    expect(await section.evaluate((node) =>
      [node, ...node.querySelectorAll("*")].filter((el) => getComputedStyle(el).animationName !== "none").length,
    )).toBe(0);

    // The round trips the table shows, downloaded cell for cell.
    await page.getByTestId("research-analytics-disclosure-toggle").click();
    const [analytics] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === `/api/v1/jobs/${id}/analytics`),
      page.getByRole("button", { name: "Show trades and risk" }).click(),
    ]);
    const served = (await analytics.json()) as { basis: string; trades: Array<Record<string, unknown>> };
    expect(served.trades.some((trade) => trade.exit_kind === "stop")).toBe(true);
    expect(served.trades.some((trade) => trade.stop_fill === null)).toBe(true);
    const exportButton = page.getByRole("button", { name: "Export round trips (CSV)" });
    expect(await height(exportButton)).toBeGreaterThanOrEqual(44);
    if (width > 640) {
      // Sized to its words on a wide screen, like the research card's other buttons.
      const fit = await widthAgainstWords(exportButton);
      expect(fit.box).toBeLessThanOrEqual(fit.words + 64);
    }
    const [file] = await Promise.all([page.waitForEvent("download"), exportButton.click()]);
    expect(file.suggestedFilename()).toMatch(new RegExp(`^krellbot-backtest-round-trips-${escaped(id)}-\\d{14}\\.csv$`));
    const csv = await readFile((await file.path())!, "utf8");
    expect(csv.endsWith("\r\n")).toBe(true);
    const [header, ...lines] = csv.slice(0, -2).split("\r\n");
    expect(header.split(",")).toEqual([...COLUMNS, "basis"]);
    expect(lines.map((line) => {
      const cells = line.split(",");
      return Object.fromEntries(COLUMNS.map((name, index) =>
        [name, WHOLE.has(name) ? Number(cells[index]) : cells[index] === "" ? null : cells[index]]));
    })).toEqual(served.trades.map((trade) => Object.fromEntries(COLUMNS.map((name) => [name, trade[name]]))));
    expect(lines.every((line) => line.endsWith(`,${served.basis}`))).toBe(true);
    await expect(page.getByTestId("research-analytics-trades-export-status")).toHaveText(
      new RegExp(`^Saved ${served.trades.length} backtest round trips? to krellbot-backtest-round-trips-${escaped(id)}-\\d{14}\\.csv\\.$`),
    );
    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(1);
    journey.assertGuards();
  });
}
