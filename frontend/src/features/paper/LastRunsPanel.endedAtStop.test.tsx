/**
 * Paper runs dates a stopped run's end at its stop (M39.37): the time its
 * stop's receipt recorded, served as `ended_ts_ms`, not its last check. A
 * run still running shows no end time. A run stopped before stop times were
 * recorded shows its last check, and its title says so. Every run here is
 * a fixture standing in for the loopback paper API.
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

async function endedCell(runs: Record<string, unknown>[], pair: string): Promise<HTMLTableCellElement> {
  render(<LastRunsPanel client={httpClient(runs)} />);
  await waitFor(() => {
    expect(screen.getByTestId("paper-last-runs-table")).toBeDefined();
  });
  const row = screen.getByTestId(`paper-last-runs-row-binance-${pair}`) as HTMLTableRowElement;
  return row.querySelector('td[data-label="Ended"]') as HTMLTableCellElement;
}

describe("LastRunsPanel — Ended is the stop time", () => {
  it("shows a stopped run's stop time, not its last check", async () => {
    const cell = await endedCell([wireRun({ ended_ts_ms: STOPPED_AT })], "BTCUSDT");

    expect(cell.textContent).toBe(new Date(STOPPED_AT).toISOString());
    expect(cell.textContent).not.toBe(new Date(LAST_CHECK).toISOString());
    expect(cell.getAttribute("title")).toBeNull();
  });

  it("shows no end time for a run still running", async () => {
    const cell = await endedCell([wireRun({ status: "active", summary: "6 ticks, 2 fills, no refusal, active" })], "BTCUSDT");

    expect(cell.textContent).toBe("—");
    expect(cell.textContent).not.toContain("2026");
  });

  it("says when a stopped run's end is only its last check", async () => {
    const cell = await endedCell([wireRun({})], "BTCUSDT");

    expect(cell.textContent).toBe(new Date(LAST_CHECK).toISOString());
    expect(cell.getAttribute("title")).toBe("No stop time was recorded for this run. This is its last check.");
  });

  it("keeps each run's own end beside the others", async () => {
    render(
      <LastRunsPanel
        client={httpClient([
          wireRun({ ended_ts_ms: STOPPED_AT }),
          wireRun({ pair: "ETHUSDT", pack_id: "eth-run", status: "active", summary: "1 tick, 0 fills, no refusal, active" }),
        ])}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("paper-last-runs-table")).toBeDefined();
    });
    const ended = (pair: string) =>
      screen.getByTestId(`paper-last-runs-row-binance-${pair}`).querySelector('td[data-label="Ended"]')?.textContent;

    expect(ended("BTCUSDT")).toBe(new Date(STOPPED_AT).toISOString());
    expect(ended("ETHUSDT")).toBe("—");
  });
});
