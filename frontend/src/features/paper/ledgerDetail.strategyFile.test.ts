import { describe, expect, it } from "vitest";
import type { ForwardPaperLedgerEvent } from "./client";
import { ledgerDetailSummary } from "./ledgerDetail";
import { refusalHistory, summaryWithPlainRefusal } from "./refusalWords";

/**
 * A paper run whose strategy file can't be read holds new buys (run.tick_rules): with
 * `strategy_file_unreadable` it sells by the rules it started with, with
 * `strategy_rules_unavailable` only the stop recorded at entry protects it. Run says why
 * a buy was held and what to do, never the code. Fixture rows only.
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
  it("says why and what to do while the run sells by the rules it started with", () => {
    expect(tick({ reason: "entry", intent_refused: "strategy_file_unreadable", owned_qty_after: "2.49" })).toBe(
      "Buy held: the strategy file couldn't be read; put it back to buy again · holding 2.49",
    );
    expect(tick({ reason: "exit", exit_qty: "2.49", intent_refused: "strategy_file_unreadable", owned_qty_after: "0" })).toBe(
      "Sold 2.49 · Buy held: the strategy file couldn't be read; put it back to buy again",
    );
  });

  it("says only the entry stop protects the position when no copy of the rules can be read", () => {
    expect(
      tick({ reason: "flat", intent_refused: "strategy_rules_unavailable", stop_price_unavailable: true, owned_qty_after: "2.49" }),
    ).toBe(
      "Buy held: the strategy file and its saved copy couldn't be read; until the file is back, only the entry stop protects · stop rule gave no price · holding 2.49",
    );
  });

  it("reads the same in a served summary and never shows the code", () => {
    expect(summaryWithPlainRefusal("3 ticks, last refusal strategy_file_unreadable", "strategy_file_unreadable")).toBe(
      "3 ticks, last buy held: the strategy file couldn't be read; put it back to buy again",
    );
    for (const code of ["strategy_file_unreadable", "strategy_rules_unavailable"]) {
      expect(refusalHistory(code)).not.toContain("_");
    }
  });
});
