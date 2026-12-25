import { describe, expect, it } from "vitest";
import type { ForwardPaperLedgerEvent } from "./client";
import { ledgerDetailSummary } from "./ledgerDetail";
import { refusalHistory, summaryWithPlainRefusal } from "./refusalWords";

/**
 * A paper run whose strategy file can't be read holds new buys (run.tick_rules): with
 * `strategy_file_unreadable` it follows the rules it started with, not any edit since;
 * with `strategy_rules_unavailable` no candle is read for it, so nothing checks its stop
 * until the file is back. Run says why a buy was held and what to do, never the code.
 * Fixture rows only.
 */
function tick(detail: Record<string, unknown>): string {
  const row: ForwardPaperLedgerEvent = {
    ts: 1_764_426_692,
    kind: "tick",
    venue: "kraken",
    pack: "sui-plan",
    pair: "SUIUSD",
    detail: { pair: "SUIUSD", mode: "paper", entry_qty: "0", exit_qty: "0", stop_qty: "0", ...detail },
  };
  return ledgerDetailSummary(row);
}

describe("a buy held because the strategy file can't be read", () => {
  it("says why, that edits since stop applying, and what to do while the run sells by the rules it started with", () => {
    expect(tick({ reason: "entry", intent_refused: "strategy_file_unreadable", owned_qty_after: "2.49" })).toBe(
      "Buy held: the strategy file couldn't be read, so the run follows the rules it started with, not any edit since; put the file back, or stop and start the run, to buy again · holding 2.49",
    );
    expect(tick({ reason: "exit", exit_qty: "2.49", intent_refused: "strategy_file_unreadable", owned_qty_after: "0" })).toBe(
      "Sold 2.49 · Buy held: the strategy file couldn't be read, so the run follows the rules it started with, not any edit since; put the file back, or stop and start the run, to buy again",
    );
  });

  it("says Krellbot can't check the stop until the file is back when no copy of the rules can be read", () => {
    // Such a check reads no candle: the tick records no_candles with the code, and no quantities.
    const row: ForwardPaperLedgerEvent = {
      ts: 1_764_426_692,
      kind: "tick",
      venue: "kraken",
      pack: "sui-plan",
      pair: "SUIUSD",
      detail: { pair: "SUIUSD", mode: "paper", reason: "no_candles", intent_refused: "strategy_rules_unavailable" },
    };
    expect(ledgerDetailSummary(row)).toBe(
      "Buy held: the strategy file and its saved copy couldn't be read; until the file is back, Krellbot can't check this position's stop",
    );
    expect(ledgerDetailSummary({ ...row, detail: { pair: "SUIUSD", mode: "paper", reason: "no_candles" } })).toBe(
      "No market data to read",
    );
  });

  it("reads the same in a served summary and never shows the code", () => {
    expect(summaryWithPlainRefusal("3 ticks, last refusal strategy_file_unreadable", "strategy_file_unreadable")).toBe(
      "3 ticks, last buy held: the strategy file couldn't be read, so the run follows the rules it started with, not any edit since; put the file back, or stop and start the run, to buy again",
    );
    for (const code of ["strategy_file_unreadable", "strategy_rules_unavailable"]) {
      expect(refusalHistory(code)).not.toContain("_");
    }
  });
});
