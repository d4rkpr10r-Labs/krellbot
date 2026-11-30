import { describe, expect, it } from "vitest";
import type { ForwardPaperLedgerEvent } from "./client";
import { ledgerDetailSummary } from "./ledgerDetail";

/**
 * The forward ledger's Detail in plain words (M40.9): what each entry says
 * a person needs, by kind, from the fields the engine already sends. The
 * exact detail stays under the row's Details disclosure. Fixture rows only.
 */
function row(kind: string, detail: Record<string, unknown>): ForwardPaperLedgerEvent {
  return { ts: 1_764_426_692, kind, venue: "kraken", pack: "sol-breakout", pair: "SOLUSD", detail };
}

function tick(detail: Record<string, unknown>): string {
  return ledgerDetailSummary(
    row("tick", { pair: "SOLUSD", mode: "paper", entry_qty: "0", exit_qty: "0", stop_qty: "0", owned_qty_after: "0", ...detail }),
  );
}

describe("the forward ledger's Detail in plain words", () => {
  it("says a paper run started, with its pack version when it has one", () => {
    expect(ledgerDetailSummary(row("arm", { mode: "paper", pack_version: "1.0.0" }))).toBe(
      "Paper run started, version 1.0.0",
    );
    expect(ledgerDetailSummary(row("arm", { mode: "paper" }))).toBe("Paper run started");
  });

  it("says which side a fill took", () => {
    expect(ledgerDetailSummary(row("fill", { coid: "entry-SOLUSD-1", side: "buy", ts_ms: 1 }))).toBe("Buy filled");
    expect(ledgerDetailSummary(row("fill", { coid: "stop-SOLUSD-1", side: "sell", ts_ms: 1 }))).toBe("Sell filled");
  });

  it("says what a refusal held, in the same words as Paper runs", () => {
    expect(ledgerDetailSummary(row("refusal", { code: "daily_loss_limit" }))).toBe(
      "Held: today's loss reached the limit",
    );
    expect(ledgerDetailSummary(row("refusal", { code: "insufficient_cash" }))).toBe("Refused: insufficient cash");
  });

  it("says what a market check bought or sold, and what it holds after", () => {
    expect(tick({ reason: "entry", entry_qty: "2.15644", owned_qty_after: "2.15644" })).toBe(
      "Bought 2.15644 · holding 2.15644",
    );
    expect(tick({ reason: "exit", exit_qty: "2.15644" })).toBe("Sold 2.15644");
    expect(tick({ reason: "flat", stop_qty: "2.15644" })).toBe("Stop filled, sold 2.15644");
    expect(tick({ reason: "close", exit_qty: "0.5", owned_qty_after: "0" })).toBe("Closed the position, sold 0.5");
  });

  it("says when a check held or refused a buy", () => {
    expect(tick({ reason: "entry", intent_refused: "daily_loss_limit" })).toBe(
      "Buy held: today's loss reached the limit",
    );
    expect(tick({ reason: "entry", intent_refused: "insufficient_cash" })).toBe("Buy refused: insufficient cash");
    expect(tick({ reason: "entry", entries_paused: true })).toBe("Buy held: new buys were paused");
    expect(tick({ reason: "entry", entries_paused: true, kill_switch: true })).toBe(
      "Buy held: the kill switch was engaged",
    );
    expect(tick({ reason: "flat", metadata_refusal: "min_notional" })).toBe(
      "Refused by the market's order rules: min notional",
    );
    expect(tick({ reason: "flat", stop_qty: "1", intent_refused: "daily_loss_limit" })).toBe(
      "Stop filled, sold 1 · Buy held: today's loss reached the limit",
    );
  });

  it("says what a quiet check found", () => {
    expect(tick({ reason: "flat" })).toBe("Checked: no signal");
    expect(tick({ reason: "warmup" })).toBe("Checked: indicators warming up");
    expect(tick({ reason: "entry", owned_qty_after: "3" })).toBe("Checked: buy signal · holding 3");
    expect(tick({ reason: "exit" })).toBe("Checked: sell signal");
    expect(tick({ reason: "reconciled" })).toBe("Order outcome reconciled");
    expect(ledgerDetailSummary(row("tick", { reason: "no_candles", mode: "paper", pair: "SOLUSD" }))).toBe(
      "No market data to read",
    );
    expect(tick({ reason: "something_new" })).toBe("Checked: something new");
    expect(ledgerDetailSummary(row("tick", {}))).toBe("Checked");
  });

  it("rounds a long quantity like the rest of Run, never a float", () => {
    expect(tick({ reason: "entry", entry_qty: "0.100000000000000001" })).toBe("Bought 0.1");
  });

  it("falls back for a kind it doesn't know, pointing to the exact detail", () => {
    expect(ledgerDetailSummary(row("rebalance", { anything: 1 }))).toBe("No summary; see Details");
  });
});
