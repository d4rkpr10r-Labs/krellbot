/**
 * Paper runs rounds each fill's amounts for the screen only (M39.41): a
 * quantity or a price shows exactly as sent up to 8 places and rounds only
 * past 8, and a fee rounds to the quote's cents, reading "under 0.01" when
 * it is not zero but rounds to it. Each rounded cell keeps the exact engine
 * value in its `title`. On a phone the runs table reflows into one
 * stacked card per run, so a venue, a pair or a timestamp never breaks
 * mid-word. Fixture numbers only, not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperHistory, PaperRunFills, PaperRunsClient } from "./client";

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
      summary: "3 ticks, 2 fills, no refusal, active",
      recent_fills: [
        { coid: "entry-DOGEUSD-1", side: "buy", ts_ms: TS },
        { coid: "stop-DOGEUSD-1", side: "sell", ts_ms: TS },
      ],
    },
  ],
};

const FILLS: PaperRunFills = {
  schema_version: "1",
  venue: "kraken",
  pair: "DOGEUSD",
  base: "DOGE",
  quote: "USD",
  fills: [
    { coid: "entry-DOGEUSD-1", side: "buy", kind: "market", qty: "1230.500000004", price: "0.081200004", fee: "0.0034", trigger: null, ts_ms: TS },
    { coid: "stop-DOGEUSD-1", side: "sell", kind: "stop", qty: "1230.50000", price: "0.07970", fee: "0.2650", trigger: "0.080000001", ts_ms: TS },
  ],
};

function client(): PaperClient & PaperRunsClient {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockImplementation(async () => structuredClone(HISTORY)),
    listRunFills: vi.fn().mockResolvedValue(FILLS),
  } as unknown as PaperClient & PaperRunsClient;
}

function cells(row: Element): HTMLElement[] {
  return Array.from(row.querySelectorAll("td"));
}

describe("Paper runs shows each fill's amounts rounded for the screen", () => {
  it("rounds a quantity, price or trigger only past 8 places and a fee to cents, keeping exact values in titles", async () => {
    render(<LastRunsPanel client={client()} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeDefined());
    fireEvent.click(screen.getByTestId("paper-last-runs-row-kraken-DOGEUSD"));
    const table = screen.getByTestId("paper-last-runs-fills-table");
    await waitFor(() => expect(table.textContent).toContain("0.0812 USD"));

    const [buy, sell] = Array.from(table.querySelectorAll("tbody tr"));
    // Time, Pair, Side, Qty, Price, Fee, Stop trigger, Coid.
    expect(cells(buy).slice(3, 7).map((cell) => cell.textContent)).toEqual([
      "1230.5 DOGE",
      "0.0812 USD",
      "under 0.01 USD",
      "—",
    ]);
    expect(cells(buy)[3].querySelector("[title='1230.500000004 DOGE']")).not.toBeNull();
    expect(cells(buy)[4].querySelector("[title='0.081200004 USD']")).not.toBeNull();
    expect(cells(buy)[5].querySelector("[title='0.0034 USD']")).not.toBeNull();

    // Up to 8 places a quantity and a price read as sent, trailing zeros and all.
    // 0.2650 is a tie at the cent: half to even keeps 0.26, not 0.27.
    expect(cells(sell).slice(3, 7).map((cell) => cell.textContent)).toEqual([
      "1230.50000 DOGE",
      "0.07970 USD",
      "0.26 USD",
      "0.08 USD",
    ]);
    expect(cells(sell)[3].querySelector("[title]")).toBeNull();
    expect(cells(sell)[4].querySelector("[title]")).toBeNull();
    expect(cells(sell)[6].querySelector("[title='0.080000001 USD']")).not.toBeNull();
  });
});

describe("Paper runs on a phone", () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const css = readFileSync(join(here, "LastRunsPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

  function rule(selector: string): string {
    const at = narrow.indexOf(`${selector} {`);
    expect(at, `${selector} has a phone rule`).toBeGreaterThanOrEqual(0);
    return narrow.slice(at, narrow.indexOf("}", at));
  }

  it("reflows the runs table into stacked cards with no sideways width of its own", () => {
    expect(narrow).toMatch(/\.kbot-paper-runs__table tr,[\s\S]*?\.kbot-paper-runs__table td\s*\{\s*display:\s*block;/);
    expect(rule(".kbot-paper-runs .kbot-paper-runs__table")).toMatch(/min-width:\s*0;/);
    expect(rule(".kbot-paper-runs .kbot-paper-runs__table td[data-label]::before")).toMatch(/content:\s*attr\(data-label\)/);
  });

  it("keeps a venue, a pair and a timestamp whole at every width", () => {
    const wide = css.slice(0, css.indexOf("@media (max-width: 640px)"));
    const whole =
      /\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__venue,\s*\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__pair,\s*\.kbot-paper-runs \.kbot-paper-runs__table \.kbot-paper-runs__ts\s*\{\s*white-space:\s*nowrap;\s*overflow-wrap:\s*normal;\s*\}/;
    expect(wide).toMatch(whole);
    expect(narrow).not.toMatch(/\.kbot-paper-runs__(?:venue|pair|ts)[^{]*\{[^}]*overflow-wrap:\s*anywhere/);
  });

  it("names every run cell for the stacked card", async () => {
    render(<LastRunsPanel client={client()} />);
    const row = await screen.findByTestId("paper-last-runs-row-kraken-DOGEUSD");
    expect(cells(row).map((cell) => cell.getAttribute("data-label"))).toEqual([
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
