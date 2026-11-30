/**
 * Paper runs dates a stopped run's end at its stop (M39.37): the time its
 * stop's receipt recorded, served as `ended_ts_ms`, not its last check. A
 * run still running has no end time: it reads "Still running". When a
 * stopped run's stop time isn't known, the cell shows its last check and
 * says, in visible text, that the stop time is unknown. Every run here is a
 * fixture standing in for the loopback paper API.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import { createHttpClient } from "./client";
import type { PaperClient, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const LAST_CHECK = Date.UTC(2026, 10, 29, 14, 31, 32);
const STOPPED_AT = Date.UTC(2026, 10, 29, 14, 35, 0);

function wireRun(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    venue: "binance",
    pair: "BTCUSDT",
    pack_id: "btc-sma",
    first_ts_ms: Date.UTC(2026, 10, 29, 9, 0, 0),
    last_ts_ms: LAST_CHECK,
    ended_ts_ms: null,
    ticks_total: 6,
    last_refusal_code: null,
    mode: "paper",
    status: "closed",
    summary: "6 ticks, 2 fills, no refusal, closed",
    recent_fills: [],
    ...overrides,
  };
}

/** The real HTTP adapter over a stubbed `/api/v1/paper/history` body. */
function httpClient(runs: Record<string, unknown>[]): PaperClient & PaperRunsClient {
  const body = { schema_version: "1", runs };
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => body } as Response),
  );
  return createHttpClient();
}

async function renderRuns(runs: Record<string, unknown>[]): Promise<void> {
  render(<LastRunsPanel client={httpClient(runs)} />);
  await waitFor(() => {
    expect(screen.getByTestId("paper-last-runs-table")).toBeDefined();
  });
}

function endedCell(pair: string): HTMLTableCellElement {
  const row = screen.getByTestId(`paper-last-runs-row-binance-${pair}`) as HTMLTableRowElement;
  return row.querySelector('td[data-label="Ended"]') as HTMLTableCellElement;
}

describe("LastRunsPanel — Ended is the stop time", () => {
  it("shows a stopped run's stop time, not its last check", async () => {
    await renderRuns([wireRun({ ended_ts_ms: STOPPED_AT })]);
    const cell = endedCell("BTCUSDT");

    expect(cell.textContent).toBe(new Date(STOPPED_AT).toISOString());
    expect(cell.textContent).not.toContain(new Date(LAST_CHECK).toISOString());
    expect(cell.textContent).not.toMatch(/unknown/i);
  });

  it("says a run still running is still running, with no end time", async () => {
    await renderRuns([wireRun({ status: "active", summary: "6 ticks, 2 fills, no refusal, active" })]);
    const cell = endedCell("BTCUSDT");

    expect(cell.textContent).toBe("Still running");
    expect(cell.textContent).not.toContain("2026");
  });

  it("says, in visible text, when a stopped run's stop time is unknown", async () => {
    await renderRuns([wireRun({})]);
    const cell = endedCell("BTCUSDT");

    expect(cell.textContent).toBe(`Stop time unknown. Last check: ${new Date(LAST_CHECK).toISOString()}`);
    // Visible text, not only a title: a phone and a screen reader both get it.
    const note = cell.querySelector(".kbot-paper-runs__ended-unknown");
    expect(note?.textContent).toBe("Stop time unknown. Last check:");
    expect(cell.getAttribute("title")).toBeNull();
  });

  it("never says the stop time is unknown when it was recorded, or for a run still running", async () => {
    await renderRuns([
      wireRun({ ended_ts_ms: STOPPED_AT }),
      wireRun({ pair: "ETHUSDT", pack_id: "eth-run", status: "active", summary: "1 tick, 0 fills, no refusal, active" }),
    ]);

    for (const pair of ["BTCUSDT", "ETHUSDT"]) {
      expect(endedCell(pair).textContent).not.toMatch(/unknown/i);
      expect(endedCell(pair).querySelector(".kbot-paper-runs__ended-unknown")).toBeNull();
    }
  });

  it("shows no note beside a last check it can't read", async () => {
    await renderRuns([wireRun({ last_ts_ms: 0 })]);

    expect(endedCell("BTCUSDT").textContent).toBe("—");
  });

  it("keeps each run's own end beside the others", async () => {
    await renderRuns([
      wireRun({ ended_ts_ms: STOPPED_AT }),
      wireRun({ pair: "ETHUSDT", pack_id: "eth-run", status: "active", summary: "1 tick, 0 fills, no refusal, active" }),
    ]);

    expect(endedCell("BTCUSDT").textContent).toBe(new Date(STOPPED_AT).toISOString());
    expect(endedCell("ETHUSDT").textContent).toBe("Still running");
  });
});
