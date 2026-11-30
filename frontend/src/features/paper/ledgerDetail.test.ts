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
    expect(tick({ reason: "entry", metadata_refusal: "metadata_stale" })).toBe(
      "Checked: buy signal · the market's trading rules couldn't be used: metadata stale",
    );
    expect(tick({ reason: "flat", stop_qty: "1", intent_refused: "daily_loss_limit" })).toBe(
      "Stop filled, sold 1 · Buy held: today's loss reached the limit",
    );
  });

  // `run.tick` records `intent_refused` for refused exits, stop repairs, repair exits and
  // store errors too, on ticks of any reason; only an entry that bought nothing on a flat
  // position is surely a buy. An operator close records its own sell's refusal.
  it("never calls a refused sell, close, stop repair or store refusal a refused buy", () => {
    expect(tick({ reason: "exit", intent_refused: "insufficient_funds", owned_qty_after: "2.5" })).toBe(
      "Order refused: insufficient funds · holding 2.5",
    );
    expect(tick({ reason: "close", intent_refused: "order_rejected", entries_paused: true, owned_qty_after: "2.5" })).toBe(
      "Close refused: order rejected · holding 2.5",
    );
    expect(
      tick({ reason: "flat", intent_refused: "order_rejected", ensure_stop_failed: true, owned_qty_after: "2.5" }),
    ).toBe("Order refused: order rejected · stop not placed · holding 2.5");
    // An entry signal while holding is a stop repair, not a buy.
    expect(
      tick({ reason: "entry", intent_refused: "store_full", ensure_stop_failed: true, owned_qty_after: "2.5" }),
    ).toBe("Order refused: store full · stop not placed · holding 2.5");
    expect(tick({ reason: "entry", intent_refused: "store_full", owned_qty_after: "2.5" })).toBe(
      "Order refused: store full · holding 2.5",
    );
  });

  it("says an engine-wide refusal once, by what refused it", () => {
    const store = { reason: "store_refused", mode: "paper", pair: "SOLUSD", code: "store_busy", intent_refused: "store_busy" };
    expect(ledgerDetailSummary(row("tick", store))).toBe("The order store refused: store busy");
    expect(ledgerDetailSummary(row("tick", { reason: "live_refused", mode: "live", pair: "SOLUSD", code: "paper_only" }))).toBe(
      "Live trading refused: paper only",
    );
    expect(ledgerDetailSummary(row("tick", { reason: "live_fenced", mode: "live", pair: "SOLUSD", code: "restore_fence" }))).toBe(
      "Live trading fenced: restore fence",
    );
  });

  it("says a close that sold nothing yet was only requested", () => {
    expect(tick({ reason: "close", entries_paused: true, owned_qty_after: "2.5" })).toBe("Close requested · holding 2.5");
  });

  it("keeps the safety flags a check records", () => {
    expect(tick({ reason: "flat", ensure_stop_failed: true, owned_qty_after: "2.5" })).toBe(
      "Checked: no signal · stop not placed · holding 2.5",
    );
    expect(tick({ reason: "flat", stop_price_unavailable: true, owned_qty_after: "2.5" })).toBe(
      "Checked: no signal · stop rule gave no price · holding 2.5",
    );
    expect(tick({ reason: "exit", exits_held_by: ["sell-1"], owned_qty_after: "2.5" })).toBe(
      "Checked: sell signal · sells held until an unlinked sale is resolved · holding 2.5",
    );
    expect(tick({ reason: "exit", exits_pending: ["exit-1"], owned_qty_after: "2.5" })).toBe(
      "Checked: sell signal · sells held until an earlier sale settles · holding 2.5",
    );
    expect(tick({ reason: "entry", entries_blocked: true })).toBe("Checked: buy signal · new buys blocked by the license");
    expect(tick({ reason: "flat", ensure_stop_failed: false, stop_price_unavailable: false, entries_blocked: false })).toBe(
      "Checked: no signal",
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
