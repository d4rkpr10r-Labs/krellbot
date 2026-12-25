/**
 * The Operations journal line for a paper run whose strategy file couldn't be
 * read says why its buy was held, in plain words that stay true on an old line,
 * with what the tick sold and what the run held after it. Never the raw code.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JournalBrowsePanel } from "./JournalBrowsePanel";
import type { JournalRecordRow, OperationsClient } from "./client";

afterEach(() => {
  cleanup();
});

/** A paper tick of a run holding 2.49 SUI, as the engine writes it. */
function tick(detail: Record<string, unknown>, summary: string): JournalRecordRow {
  return {
    ts: 1_700_000_000,
    kind: "tick",
    venue: "kraken",
    pack: "sui-plan",
    bar_ts: 1_700_000_000,
    mode: "paper",
    summary,
    detail: {
      pair: "SUIUSD",
      mode: "paper",
      reason: "flat",
      entry_qty: "0",
      exit_qty: "0",
      stop_qty: "0",
      owned_qty_after: "2.49",
      entries_paused: false,
      kill_switch: false,
      intent_refused: null,
      ...detail,
    },
  };
}

function client(rows: JournalRecordRow[]): OperationsClient {
  return {
    getOperations: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    listJournal: vi.fn().mockResolvedValue(rows),
  };
}

async function detailOf(row: JournalRecordRow): Promise<string> {
  render(<JournalBrowsePanel client={client([row])} />);
  const tr = await screen.findByTestId("ops-journal-row-0");
  return tr.querySelector(".kbot-ops__journal-detail")?.textContent ?? "";
}

describe("a buy held because the strategy file couldn't be read, in the Operations journal", () => {
  it("says why, and what the run held after the tick", async () => {
    const text = await detailOf(
      tick({ intent_refused: "strategy_file_unreadable" }, "refused: strategy_file_unreadable (SUIUSD)"),
    );
    expect(text).toBe("Buy held: the strategy file couldn't be read, so the run followed the rules it started with, not any later edit · holding 2.49 (SUIUSD)");
  });

  it("shows a sale the run's own rules made in the same tick", async () => {
    const text = await detailOf(
      tick(
        { reason: "exit", exit_qty: "2.49", owned_qty_after: "0", intent_refused: "strategy_file_unreadable" },
        "kraken SUIUSD sui-plan (paper): sold 2.49",
      ),
    );
    expect(text).toBe("Sold 2.49 · Buy held: the strategy file couldn't be read, so the run followed the rules it started with, not any later edit (SUIUSD)");
  });

  it("says no prices were read and no stop was checked when no copy of the rules could be read", async () => {
    // Such a check reads no candle: the tick records no_candles with the code, bar 0 and no quantities.
    const row: JournalRecordRow = {
      ...tick({}, "refused: strategy_rules_unavailable (SUIUSD)"),
      bar_ts: 0,
      detail: { pair: "SUIUSD", mode: "paper", reason: "no_candles", intent_refused: "strategy_rules_unavailable" },
    };
    const text = await detailOf(row);
    expect(text).toBe(
      "Buy held: the strategy file and its saved copy couldn't be read, so no prices were read for the run and no stop was checked (SUIUSD)",
    );
    expect(text).not.toContain("_");
  });
});
