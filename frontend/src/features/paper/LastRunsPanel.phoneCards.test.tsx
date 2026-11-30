/**
 * Paper runs on a phone (M39.41): at 640 px and narrower each run reflows
 * into a stacked card, one labelled line per column, so a venue, a pair or a
 * timestamp never breaks mid-word and nothing scrolls sideways. The labels
 * are visual only (CSS alt text), so a cell's accessible name stays its
 * value. At every width an amount's number reads whole. Fixture numbers
 * only, not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperHistory, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const TS = Date.UTC(2026, 2, 2, 5, 0, 0);

const HISTORY: PaperHistory = {
  schema_version: "1",
  runs: [
    {
      venue: "kraken",
      pair: "DOGEUSD",
      pack_id: "doge-trend",
      first_ts_ms: TS,
      last_ts_ms: TS,
      ticks_total: 3,
      last_refusal_code: null,
      mode: "paper",
      status: "active",
      summary: "3 ticks, 0 fills, no refusal, active",
      recent_fills: [],
    },
  ],
};

function client(): PaperClient & PaperRunsClient {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockImplementation(async () => structuredClone(HISTORY)),
  } as unknown as PaperClient & PaperRunsClient;
}

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "LastRunsPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const wide = css.slice(0, css.indexOf("@media (max-width: 640px)"));
const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

function rule(source: string, selector: string): string {
  const at = source.indexOf(`${selector} {`);
  expect(at, `${selector} has a rule`).toBeGreaterThanOrEqual(0);
  return source.slice(at, source.indexOf("}", at));
}

describe("Paper runs on a phone", () => {
  it("reflows the runs table into stacked cards with no sideways width of its own", () => {
    expect(narrow).toMatch(/\.kbot-paper-runs__table tr,[\s\S]*?\.kbot-paper-runs__table td\s*\{\s*display:\s*block;/);
    expect(rule(narrow, ".kbot-paper-runs .kbot-paper-runs__table")).toMatch(/min-width:\s*0;/);
  });

  it("labels each card line with its column, as visual text only: alt text keeps it out of the cell's name", () => {
    const label = rule(narrow, ".kbot-paper-runs .kbot-paper-runs__table td[data-label]::before");
    expect(label).toMatch(/content:\s*attr\(data-label\)\s*\/\s*"";/);
  });

  it("keeps a venue, a pair and a timestamp whole at every width", () => {
    const whole =
      /\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__venue,\s*\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__pair,\s*\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__ts\s*\{\s*white-space:\s*nowrap;\s*overflow-wrap:\s*normal;\s*\}/;
    expect(wide).toMatch(whole);
    expect(narrow).not.toMatch(/\.kbot-paper-runs__(?:venue|pair|ts)[^{]*\{[^}]*overflow-wrap:\s*anywhere/);
  });

  it("never wraps an amount's number, so a fee reads 'under 0.01' on one line", () => {
    expect(rule(wide, ".kbot-paper-runs .kbot-paper-runs__amount-number")).toMatch(/white-space:\s*nowrap;/);
  });

  it("names every run cell for the stacked card", async () => {
    render(<LastRunsPanel client={client()} />);
    const row = await screen.findByTestId("paper-last-runs-row-kraken-DOGEUSD");
    expect(Array.from(row.querySelectorAll("td")).map((cell) => cell.getAttribute("data-label"))).toEqual([
      "Venue",
      "Pair",
      "Started",
      "Ended",
      "Status",
      "Fills",
      "Last refusal",
      "Result",
      null,
    ]);
  });
});
