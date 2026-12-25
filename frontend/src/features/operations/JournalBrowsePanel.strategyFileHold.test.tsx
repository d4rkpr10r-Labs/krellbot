/**
 * The Operations journal line for a paper run whose strategy file couldn't be
 * read says why its buy was held and what to do, in plain words, with what the
 * tick sold and what the run still holds. Never the raw refusal code.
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
  it("says why and what to do, and what the run still holds", async () => {
    const text = await detailOf(
      tick({ intent_refused: "strategy_file_unreadable" }, "refused: strategy_file_unreadable (SUIUSD)"),
    );
    expect(text).toBe("Buy held: the strategy file couldn't be read; put it back to buy again · holding 2.49 (SUIUSD)");
  });

  it("shows a sale the run's own rules made in the same tick", async () => {
    const text = await detailOf(
      tick(
        { reason: "exit", exit_qty: "2.49", owned_qty_after: "0", intent_refused: "strategy_file_unreadable" },
        "refused: strategy_file_unreadable (SUIUSD)",
      ),
    );
    expect(text).toBe("Sold 2.49 · Buy held: the strategy file couldn't be read; put it back to buy again (SUIUSD)");
  });

  it("says only the entry stop protects when no copy of the rules can be read, with a stop fill beside it", async () => {
    const text = await detailOf(
      tick(
        { intent_refused: "strategy_rules_unavailable", stop_qty: "2.49", owned_qty_after: "0" },
        "refused: strategy_rules_unavailable (SUIUSD)",
      ),
    );
    expect(text).toBe(
      "Buy held: the strategy file and its saved copy couldn't be read; until the file is back, only the entry stop protects · Stop filled, sold 2.49 (SUIUSD)",
    );
    expect(text).not.toContain("_");
  });
});
