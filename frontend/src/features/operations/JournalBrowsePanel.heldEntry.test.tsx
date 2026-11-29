/**
 * The Operations journal line for an entry that the pause, the kill switch
 * or the daily loss limit held reads as held, with its reason in plain
 * words, from the fields the tick record already carries.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JournalBrowsePanel } from "./JournalBrowsePanel";
import type { JournalRecordRow, OperationsClient } from "./client";

afterEach(() => {
  cleanup();
});

/** A tick for an entry signal that bought nothing, as the engine writes it. */
function heldTick(detail: Record<string, unknown>, summary: string): JournalRecordRow {
  return {
    ts: 1_700_000_000,
    kind: "tick",
    venue: "kraken",
    pack: "mode-dca",
    bar_ts: 1_700_000_000,
    mode: "paper",
    summary,
    detail: {
      pair: "SOLUSD",
      mode: "paper",
      reason: "entry",
      decision_reason: "entry",
      entry_qty: "0",
      exit_qty: "0",
      stop_qty: "0",
      owned_qty_after: "0",
      entries_blocked: false,
      entries_paused: false,
      kill_switch: false,
      metadata_refusal: null,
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

describe("a held entry in the Operations journal", () => {
  it("reads as held by the daily loss limit, not as a raw refusal code", async () => {
    const text = await detailOf(
      heldTick({ intent_refused: "daily_loss_limit" }, "refused: daily_loss_limit (SOLUSD)"),
    );
    expect(text).toBe("Buy held: today's loss reached the limit (SOLUSD)");
  });

  it("reads as held when the day's loss couldn't be worked out", async () => {
    const text = await detailOf(
      heldTick({ intent_refused: "loss_limit_unavailable" }, "refused: loss_limit_unavailable (SOLUSD)"),
    );
    expect(text).toBe("Buy held: the day's loss couldn't be worked out (SOLUSD)");
  });

  it("reads as held by the pause, not as a bare entry", async () => {
    const text = await detailOf(
      heldTick({ entries_paused: true }, "kraken SOLUSD mode-dca (paper): entry"),
    );
    expect(text).toBe("Buy held: new buys were paused (SOLUSD)");
  });

  it("reads as held by the kill switch when that is what held it", async () => {
    const text = await detailOf(
      heldTick({ entries_paused: true, kill_switch: true }, "kraken SOLUSD mode-dca (paper): entry"),
    );
    expect(text).toBe("Buy held: the kill switch was engaged (SOLUSD)");
  });

  it("shows a stop that filled in the same tick beside the held buy", async () => {
    // J10's SOL bar 14: the stop sold, the loss crossed the limit, and the next buy was held.
    expect(
      await detailOf(
        heldTick(
          { intent_refused: "daily_loss_limit", stop_qty: "11.65794" },
          "refused: daily_loss_limit (SOLUSD)",
        ),
      ),
    ).toBe("Buy held: today's loss reached the limit · Stop filled, sold 11.65794 (SOLUSD)");
    cleanup();
    expect(
      await detailOf(
        heldTick({ entries_paused: true, stop_qty: "0.5" }, "kraken SOLUSD mode-dca (paper): stop filled, sold 0.5"),
      ),
    ).toBe("Buy held: new buys were paused · Stop filled, sold 0.5 (SOLUSD)");
  });

  it("keeps the served line for a buy, a stop fill alone, another refusal or a held-but-holding tick", async () => {
    const cases: Array<[JournalRecordRow, string]> = [
      [
        heldTick({ entry_qty: "3.06676", owned_qty_after: "3.06676" }, "kraken SOLUSD mode-dca (paper): bought 3.06676, protective stop resting"),
        "kraken SOLUSD mode-dca (paper): bought 3.06676, protective stop resting",
      ],
      [
        heldTick({ reason: "flat", decision_reason: "flat", stop_qty: "0.5" }, "kraken SOLUSD mode-dca (paper): stop filled, sold 0.5"),
        "kraken SOLUSD mode-dca (paper): stop filled, sold 0.5",
      ],
      [
        heldTick({ intent_refused: "ownership_ambiguous" }, "refused: ownership_ambiguous (SOLUSD)"),
        "refused: ownership_ambiguous (SOLUSD)",
      ],
      [
        heldTick({ entries_paused: true, owned_qty_after: "1.2" }, "kraken SOLUSD mode-dca (paper): holding 1.2, stop resting"),
        "kraken SOLUSD mode-dca (paper): holding 1.2, stop resting",
      ],
    ];
    for (const [row, expected] of cases) {
      expect(await detailOf(row)).toBe(expected);
      cleanup();
    }
  });
});
