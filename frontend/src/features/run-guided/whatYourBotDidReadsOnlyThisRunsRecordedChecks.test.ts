/**
 * What your bot did and why (M41): which forward-ledger records are this
 * run's checks, in what order, and which reasons the panel shows.
 *
 * A check counts the way the engine's own health read counts one
 * (`alerts.current_arm_ticks`): a tick with the run's venue, strategy and
 * pair, written after the run's arm. The words for what a check did are the
 * forward ledger's own (`ledgerDetailSummary`); a reason is shown only where
 * the record carries one those words leave out, and never otherwise.
 */
import { describe, expect, it } from "vitest";
import type { ForwardPaperLedger, ForwardPaperLedgerEvent } from "../paper/client";
import { ledgerDetailSummary } from "../paper/ledgerDetail";
import { botActivity, checkWhy, lastCheckOf } from "./whatYourBotDid";

const MARKET = { venue: "kraken", pair: "SOLUSD" };
const PACK = "my-sol-breakout";
const ARMED_AT = 1_797_800_000;

function event(over: Partial<ForwardPaperLedgerEvent> & { kind: string }): ForwardPaperLedgerEvent {
  return { ts: ARMED_AT, venue: "kraken", pack: PACK, pair: "SOLUSD", detail: {}, ...over };
}

function arm(over: Partial<ForwardPaperLedgerEvent> = {}): ForwardPaperLedgerEvent {
  return event({ kind: "arm", detail: { mode: "paper", pack_version: "1.0.0" }, ...over });
}

function tick(ts: number, detail: Record<string, unknown>, over: Partial<ForwardPaperLedgerEvent> = {}): ForwardPaperLedgerEvent {
  return event({ kind: "tick", ts, detail: { pair: "SOLUSD", mode: "paper", ...detail }, ...over });
}

function ledger(events: ForwardPaperLedgerEvent[], over: Partial<ForwardPaperLedger> = {}): ForwardPaperLedger {
  return {
    schema_version: "1",
    mode: "paper",
    order: "forward",
    presentation: "local_evidence",
    disclaimer: "Paper evidence — not live P&L",
    events,
    ...over,
  };
}

const FLAT = { reason: "flat", entry_qty: "0", exit_qty: "0", stop_qty: "0", owned_qty_after: "0" };
const BOUGHT = { reason: "entry", entry_qty: "0.5", exit_qty: "0", stop_qty: "0", owned_qty_after: "0.5" };

describe("which records are this run's checks", () => {
  it("lists only ticks with the run's venue, strategy and pair written after its arm, newest first", () => {
    const mine1 = tick(ARMED_AT + 3600, FLAT);
    const mine2 = tick(ARMED_AT + 7200, BOUGHT);
    const read = ledger([
      // An earlier run on the same market, stopped before this one was armed.
      arm({ ts: ARMED_AT - 90_000 }),
      tick(ARMED_AT - 80_000, BOUGHT),
      arm(),
      // Written in the arm's own second: the engine doesn't count it for this arm.
      tick(ARMED_AT, FLAT),
      mine1,
      // Another market, another exchange and another strategy.
      tick(ARMED_AT + 3600, FLAT, { pair: "ETHUSD", detail: { ...FLAT, pair: "ETHUSD", mode: "paper" } }),
      tick(ARMED_AT + 3600, FLAT, { venue: "coinbase" }),
      tick(ARMED_AT + 3600, FLAT, { pack: "someone-else" }),
      // Not checks: the fill and the refusal the ledger lists beside ticks.
      event({ kind: "fill", ts: ARMED_AT + 7200, pack: "", detail: { coid: "c1", side: "buy", ts_ms: 1 } }),
      event({ kind: "refusal", ts: ARMED_AT + 7200, detail: { code: "insufficient_cash" } }),
      mine2,
    ]);

    const activity = botActivity(read, MARKET, PACK);

    expect(activity.kind).toBe("run");
    if (activity.kind !== "run") return;
    expect(activity.checks.map((check) => check.record)).toEqual([mine2, mine1]);
    expect(activity.unplaced).toBe(0);
  });

  it("puts each check in the forward ledger's own words and keeps the record exactly as served", () => {
    const exact = tick(ARMED_AT + 60, { ...BOUGHT, entry_qty: "0.100000000000000001", owned_qty_after: "0.100000000000000001" });
    const activity = botActivity(ledger([arm(), exact]), MARKET, PACK);

    expect(activity.kind).toBe("run");
    if (activity.kind !== "run") return;
    expect(activity.checks[0].did).toBe(ledgerDetailSummary(exact));
    expect(activity.checks[0].record.detail.entry_qty).toBe("0.100000000000000001");
  });

  it("starts from the newest arm on the market, when the strategy is not known yet", () => {
    const read = ledger([arm({ ts: ARMED_AT - 50_000, pack: "older-pack" }), arm(), tick(ARMED_AT + 10, FLAT)]);

    const activity = botActivity(read, MARKET, null);

    expect(activity.kind).toBe("run");
    if (activity.kind !== "run") return;
    expect(activity.startedAt).toBe(ARMED_AT);
    expect(activity.checks).toHaveLength(1);
  });

  it("counts a check by this strategy on this exchange that didn't record its market, without listing it", () => {
    const read = ledger([arm(), tick(ARMED_AT + 10, { reason: "flat" }, { pair: null, detail: { reason: "flat", mode: "paper" } })]);

    const activity = botActivity(read, MARKET, PACK);

    expect(activity.kind).toBe("run");
    if (activity.kind !== "run") return;
    expect(activity.checks).toEqual([]);
    expect(activity.unplaced).toBe(1);
  });

  it("doesn't count another strategy's check that didn't record its market", () => {
    const pairless = { reason: "flat", mode: "paper" };
    const read = ledger([
      arm(),
      tick(ARMED_AT + 10, { reason: "flat" }, { pair: null, detail: pairless }),
      tick(ARMED_AT + 20, { reason: "flat" }, { pair: null, pack: "someone-else", detail: pairless }),
    ]);

    const activity = botActivity(read, MARKET, PACK);

    expect(activity.kind === "run" ? activity.unplaced : null).toBe(1);
  });

  it("never lists a check the record says was not paper", () => {
    const read = ledger([arm(), tick(ARMED_AT + 10, { ...FLAT, mode: "live" })]);

    const activity = botActivity(read, MARKET, PACK);

    expect(activity.kind === "run" ? activity.checks : null).toEqual([]);
  });

  it.each([
    ["no arm for this market", ledger([tick(ARMED_AT + 10, FLAT)]), PACK],
    ["an arm with no start time", ledger([arm({ ts: 0 }), tick(ARMED_AT + 10, FLAT)]), PACK],
    ["an arm for another strategy than the run's reads name", ledger([arm(), tick(ARMED_AT + 10, FLAT)]), "another-pack"],
    ["a ledger that isn't paper", ledger([arm(), tick(ARMED_AT + 10, FLAT)], { mode: "live" }), PACK],
  ])("can't match the records to the run with %s, so it lists nothing as this run's", (_case, read, packId) => {
    expect(botActivity(read, MARKET, packId)).toEqual({ kind: "unmatched" });
  });
});

describe("the reasons a check shows", () => {
  it.each([
    ["a buy on the strategy's buy signal", BOUGHT, "Why: buy signal"],
    ["a sale on the strategy's sell signal", { reason: "exit", entry_qty: "0", exit_qty: "0.5", stop_qty: "0", owned_qty_after: "0" }, "Why: sell signal"],
    ["an earlier order's outcome reconciled into a buy", { reason: "reconciled", entry_qty: "0.5", exit_qty: "0", stop_qty: "0" }, "Why: order outcome reconciled"],
    ["a buy signal whose buy was skipped for cash", { reason: "entry", entry_qty: "0", entry_skipped: "insufficient_cash", cash_for_cap: "1.2", costmin: "5" }, "Why no buy: insufficient cash"],
    ["a buy signal whose buy was skipped under the market's minimum", { reason: "entry", entry_qty: "0", entry_skipped: "minimum_not_met" }, "Why no buy: minimum not met"],
  ])("shows the recorded reason for %s", (_case, detail, why) => {
    expect(checkWhy(tick(ARMED_AT + 10, detail))).toBe(why);
  });

  it.each([
    ["a check with no reason recorded", { entry_qty: "0", exit_qty: "0", stop_qty: "0" }],
    ["a buy whose record names no reason", { entry_qty: "0.5", exit_qty: "0", stop_qty: "0" }],
    ["a buy whose record names a reason that isn't a buy signal", { reason: "flat", entry_qty: "0.5" }],
    ["a sale whose record names a reason that isn't a sell signal", { reason: "entry", exit_qty: "0.5" }],
    ["a stop fill, which is its own reason", { reason: "flat", entry_qty: "0", exit_qty: "0", stop_qty: "0.5" }],
    ["a quiet check, whose words already say why", FLAT],
    ["a warm-up check, whose words already say why", { reason: "warmup" }],
    ["a refused buy, whose words already say why", { reason: "entry", entry_qty: "0", intent_refused: "insufficient_cash" }],
    ["a held buy, whose words already say why", { reason: "entry", entry_qty: "0", entries_paused: true }],
    ["an empty skip code", { reason: "entry", entry_qty: "0", entry_skipped: "" }],
    ["a reconciled order outcome that bought and sold nothing, whose words already say it", { reason: "reconciled", entry_qty: "0", exit_qty: "0", stop_qty: "0" }],
    ["a skipped buy whose record also names a refusal, whose words say the refusal", { reason: "entry", entry_qty: "0", entry_skipped: "insufficient_cash", intent_refused: "insufficient_cash" }],
  ])("writes no reason for %s", (_case, detail) => {
    expect(checkWhy(tick(ARMED_AT + 10, detail))).toBeNull();
  });

  it("writes no reason for anything but a tick", () => {
    expect(checkWhy(event({ kind: "fill", detail: { side: "buy", entry_skipped: "insufficient_cash" } }))).toBeNull();
  });
});

describe("the run's last market check, from the health read", () => {
  it("is the check's time when the read names one, none when it says there was none, and unknown otherwise", () => {
    expect(lastCheckOf({ armed: true, state: "checked", last_check: ARMED_AT + 60 })).toBe(ARMED_AT + 60);
    expect(lastCheckOf({ armed: true, state: "waiting", last_check: null })).toBeNull();
    // A failed health read: the hook reads it as unavailable, with no check named.
    expect(lastCheckOf({ armed: true, state: "unavailable" })).toBeUndefined();
    expect(lastCheckOf({ armed: false })).toBeUndefined();
    expect(lastCheckOf(null)).toBeUndefined();
  });

  it("keeps a check the read names whatever state it reports, as when the strategy's timeframe can't be read", () => {
    expect(lastCheckOf({ armed: true, state: "unavailable", last_check: ARMED_AT + 60 })).toBe(ARMED_AT + 60);
  });
});
