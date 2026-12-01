// The viewer's zone and "now" are pinned, so the plain times below never depend on the host.
process.env.TZ = "America/New_York";

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperHistory, PaperRun, PaperRunsClient } from "./client";

/**
 * Paper runs reads its times as the viewer's local time in plain words
 * (M40.9), with the exact stamp in a `title`; a running run has no end.
 * The served `last_ts_ms` is the run's latest journalled check, so for a
 * run that is still active it is not an end time. Fixture times only.
 */
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);
const STARTED = Date.UTC(2026, 10, 29, 14, 31, 32);
const LAST_CHECK = Date.UTC(2026, 10, 30, 2, 0, 0);
const FILLED = Date.UTC(2026, 10, 29, 15, 0, 5);
const LAST_YEAR = Date.UTC(2025, 2, 2, 5, 0, 0);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

function run(overrides: Partial<PaperRun>): PaperRun {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "sol-breakout",
    first_ts_ms: STARTED,
    last_ts_ms: LAST_CHECK,
    ticks_total: 12,
    last_refusal_code: null,
    mode: "paper",
    status: "active",
    summary: "12 ticks, 1 fill, no refusal, active",
    recent_fills: [{ coid: "entry-SOLUSD-1", side: "buy", ts_ms: FILLED }],
    ...overrides,
  };
}

function client(runs: PaperRun[]): PaperClient & PaperRunsClient {
  const history: PaperHistory = { schema_version: "1", runs };
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockImplementation(async () => structuredClone(history)),
  } as unknown as PaperClient & PaperRunsClient;
}

function cells(testId: string): { started: HTMLElement; ended: HTMLElement } {
  const row = screen.getByTestId(testId) as HTMLTableRowElement;
  return { started: row.cells[2], ended: row.cells[3] };
}

describe("Paper runs times in plain local words", () => {
  it("shows when a run started as a local time, with the exact stamp in its title", async () => {
    render(<LastRunsPanel client={client([run({})])} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeTruthy());
    const { started } = cells("paper-last-runs-row-kraken-SOLUSD");
    expect(started.textContent).toBe("Nov 29, 9:31 AM");
    const time = started.querySelector("time");
    expect(time?.getAttribute("title")).toBe("2026-11-29T14:31:32.000Z");
    expect(time?.getAttribute("dateTime")).toBe("2026-11-29T14:31:32.000Z");
  });

  it("gives a run that is still running no Ended time", async () => {
    render(<LastRunsPanel client={client([run({})])} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeTruthy());
    const { ended } = cells("paper-last-runs-row-kraken-SOLUSD");
    expect(ended.textContent).toBe("Still running");
    expect(ended.querySelector("time")).toBeNull();
    expect(ended.getAttribute("data-label")).toBe("Ended");
  });

  it("shows when a stopped run ended, with the year when it isn't this one", async () => {
    render(
      <LastRunsPanel
        client={client([
          run({ status: "closed", summary: "12 ticks, 1 fill, no refusal, closed" }),
          run({ pair: "ETHUSD", status: "closed", first_ts_ms: LAST_YEAR, last_ts_ms: LAST_YEAR, recent_fills: [] }),
        ])}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeTruthy());
    const sol = cells("paper-last-runs-row-kraken-SOLUSD");
    expect(sol.ended.textContent).toBe("Stop time unknown. Last check: Nov 29, 9:00 PM");
    expect(sol.ended.querySelector("time")?.getAttribute("title")).toBe("2026-11-30T02:00:00.000Z");
    const eth = cells("paper-last-runs-row-kraken-ETHUSD");
    expect([eth.started.textContent, eth.ended.textContent]).toEqual([
      "Mar 2, 2025, 12:00 AM",
      "Stop time unknown. Last check: Mar 2, 2025, 12:00 AM",
    ]);
  });

  it("shows each fill's time as a local time that a phone may break only between the date and the clock", async () => {
    render(<LastRunsPanel client={client([run({})])} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeTruthy());
    fireEvent.click(screen.getByTestId("paper-last-runs-row-kraken-SOLUSD"));
    const stamp = screen.getByTestId("paper-last-runs-fills-table").querySelector("tbody td") as HTMLElement;
    expect(stamp.textContent).toBe("Nov 29, 10:00 AM");
    const time = stamp.querySelector("time");
    expect(time?.getAttribute("title")).toBe("2026-11-29T15:00:05.000Z");
    expect(time?.innerHTML).toBe('Nov 29, <br class="kbot-paper-runs__stamp-break">10:00 AM');
  });

  it("shows no raw ISO stamp anywhere in the runs or the fills", async () => {
    render(<LastRunsPanel client={client([run({}), run({ pair: "ETHUSD", status: "closed" })])} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeTruthy());
    fireEvent.click(screen.getByTestId("paper-last-runs-row-kraken-SOLUSD"));
    expect(screen.getByTestId("paper-last-runs-panel").textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}/);
  });
});
