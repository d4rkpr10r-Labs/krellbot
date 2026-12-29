import { formatQuantity } from "../../components/format/decimalFormat";
import type { ForwardPaperLedgerEvent } from "./client";
import { HELD_BY_KILL_SWITCH, HELD_BY_PAUSE, heldEntriesClause, inLine, refusalHistory } from "./refusalWords";

/**
 * The forward ledger's Detail in plain words (M40.9), by entry kind, from
 * the fields `application/paper.project_forward_paper_ledger` sends:
 * - arm: `mode`, `pack_version`;
 * - tick: the tick journal's detail as `run.tick` writes it (`reason`, the
 *   bought, sold and stop quantities, `owned_qty_after`, `intent_refused`,
 *   `metadata_refusal`, `entry_skipped`, `code`, and the flags `entries_paused`,
 *   `kill_switch`, `entries_blocked`, `ensure_stop_failed`,
 *   `stop_price_unavailable`, `exits_held_by`, `exits_pending`);
 * - fill: `coid`, `side`, `ts_ms`;
 * - refusal: `code`.
 * The words are history, like the journal's, and never name a side the
 * record doesn't prove. A kind with no words points to the exact detail,
 * which the row keeps under Details.
 */

export const NO_SUMMARY = "No summary; see Details";

type Detail = Record<string, unknown>;

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** A positive engine quantity, as Run shows quantities ("0.1" for 0.100000000000000001); null for none. */
function quantity(value: unknown): string | null {
  const raw = text(value);
  if (raw === "" || !(Number(raw) > 0)) {
    return null;
  }
  return formatQuantity(raw) ?? raw;
}

/** A code's plain words for the middle of a line: "insufficient cash". */
function codeWords(code: string): string {
  return inLine(refusalHistory(code));
}

/** "Held: today's loss reached the limit" or "Refused: insufficient cash"; "Refused" with no code. */
function refusalWords(code: string): string {
  if (code === "") {
    return "Refused";
  }
  return heldEntriesClause(code) !== null ? refusalHistory(code) : `Refused: ${codeWords(code)}`;
}

/** A refusal of the whole tick, said once by what refused it (its `code`, which `intent_refused` repeats). */
const TICK_REFUSED: ReadonlyMap<string, string> = new Map([
  ["store_refused", "The order store refused"],
  ["live_refused", "Live trading refused"],
  ["live_fenced", "Live trading fenced"],
]);

/**
 * What the record's `intent_refused` refused. `run.tick` records it for a
 * refused entry, exit, stop repair or repair exit, and for a store error
 * while holding an unlinked sale, on a tick of any reason. So:
 * - the daily loss limit's codes, recorded only for an entry, hold a buy;
 * - an operator close (`reason` "close") records its own sell's refusal;
 * - an entry signal that bought nothing on a flat position, with no stop
 *   to repair, is surely a buy;
 * - anything else is an order, with no side.
 */
function intentRefused(d: Detail, code: string, held: string | null): string {
  if (heldEntriesClause(code) !== null) {
    return `Buy ${codeWords(code)}`;
  }
  if (d.reason === "close") {
    return `Close refused: ${codeWords(code)}`;
  }
  if (d.reason === "entry" && held === null && d.ensure_stop_failed !== true) {
    return `Buy refused: ${codeWords(code)}`;
  }
  return `Order refused: ${codeWords(code)}`;
}

/** A check that bought, sold and held nothing, by what its rules found. */
const QUIET_REASONS: ReadonlyMap<string, string> = new Map([
  ["flat", "Checked: no signal"],
  ["warmup", "Checked: indicators warming up"],
  ["entry", "Checked: buy signal"],
  ["exit", "Checked: sell signal"],
  ["reconciled", "Order outcome reconciled"],
  ["close", "Close requested"],
]);

function nonEmpty(value: unknown): boolean {
  return Array.isArray(value) ? value.length > 0 : value !== undefined && value !== null && value !== false && value !== "";
}

/** The safety flags a check records, as short clauses. */
function safetyClauses(d: Detail): string[] {
  const clauses: string[] = [];
  if (d.ensure_stop_failed === true) {
    clauses.push("stop not placed");
  }
  if (d.stop_price_unavailable === true) {
    clauses.push("stop rule gave no price");
  }
  if (nonEmpty(d.exits_held_by)) {
    clauses.push("sells held until an unlinked sale is resolved");
  }
  if (nonEmpty(d.exits_pending)) {
    clauses.push("sells held until an earlier sale settles");
  }
  if (d.entries_blocked === true) {
    clauses.push("new buys blocked by the license");
  }
  const metadata = text(d.metadata_refusal);
  if (metadata !== "") {
    clauses.push(`the market's trading rules couldn't be used: ${codeWords(metadata)}`);
  }
  return clauses;
}

function tickSummary(d: Detail, separateReason: boolean): string {
  const reason = text(d.reason);
  if (reason === "no_candles") {
    // A paper run with no rules to follow reads no candle and says why (`strategy_rules_unavailable`).
    const unread = text(d.intent_refused);
    return unread !== "" ? intentRefused(d, unread, null) : "No market data to read";
  }
  const tickRefused = TICK_REFUSED.get(reason);
  if (tickRefused !== undefined) {
    const code = text(d.code) || text(d.intent_refused);
    return code !== "" ? `${tickRefused}: ${codeWords(code)}` : tickRefused;
  }
  const stop = quantity(d.stop_qty);
  const sold = quantity(d.exit_qty);
  const bought = quantity(d.entry_qty);
  const held = quantity(d.owned_qty_after);
  const main: string[] = [];
  if (stop !== null) {
    main.push(`Stop filled, sold ${stop}`);
  }
  if (sold !== null) {
    main.push(reason === "close" ? `Closed the position, sold ${sold}` : `Sold ${sold}`);
  }
  if (bought !== null) {
    main.push(`Bought ${bought}`);
  }
  const refused = text(d.intent_refused);
  if (refused !== "") {
    main.push(intentRefused(d, refused, held));
  } else if (reason === "entry" && d.entries_paused === true && main.length === 0 && held === null) {
    main.push(`Buy ${inLine(d.kill_switch === true ? HELD_BY_KILL_SWITCH : HELD_BY_PAUSE)}`);
  } else if (!separateReason && reason === "entry" && main.length === 0 && text(d.entry_skipped) !== "") {
    if (d.entry_skipped === "insufficient_cash") {
      main.push("Buy skipped: not enough cash within the spending limit");
    } else if (d.entry_skipped === "minimum_not_met") {
      main.push("Buy skipped: below the market minimum");
    } else {
      main.push("Buy skipped");
    }
  }
  if (main.length === 0) {
    main.push(QUIET_REASONS.get(reason) ?? (reason === "" ? "Checked" : `Checked: ${codeWords(reason)}`));
  }
  const parts = [...main, ...safetyClauses(d)];
  if (held !== null) {
    parts.push(`holding ${held}`);
  }
  return parts.join(" · ");
}

/** The row's Detail in plain words. */
export function ledgerDetailSummary(
  row: ForwardPaperLedgerEvent,
  { separateReason = false }: { separateReason?: boolean } = {},
): string {
  const d = row.detail;
  switch (row.kind) {
    case "arm": {
      const version = text(d.pack_version);
      return version !== "" ? `Paper run started, version ${version}` : "Paper run started";
    }
    case "tick":
      return tickSummary(d, separateReason);
    case "fill":
      return d.side === "buy" ? "Buy filled" : d.side === "sell" ? "Sell filled" : "Filled";
    case "refusal":
      return refusalWords(text(d.code));
    default:
      return NO_SUMMARY;
  }
}
