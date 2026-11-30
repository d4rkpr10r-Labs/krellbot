import { formatQuantity } from "../../components/format/decimalFormat";
import type { ForwardPaperLedgerEvent } from "./client";
import { HELD_BY_KILL_SWITCH, HELD_BY_PAUSE, heldEntriesClause, inLine, refusalHistory } from "./refusalWords";

/**
 * The forward ledger's Detail in plain words (M40.9), by entry kind, from
 * the fields `application/paper.project_forward_paper_ledger` sends:
 * - arm: `mode`, `pack_version`;
 * - tick: the tick journal's detail (`reason`, the bought, sold and stop
 *   quantities, `owned_qty_after`, `intent_refused`, `metadata_refusal`,
 *   `entries_paused`, `kill_switch`);
 * - fill: `coid`, `side`, `ts_ms`;
 * - refusal: `code`.
 * The words are history, like the journal's. A kind with no words points
 * to the exact detail, which the row keeps under Details.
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

/** "Held: today's loss reached the limit" or "Refused: insufficient cash"; "Refused" with no code. */
function refusalWords(code: string): string {
  if (code === "") {
    return "Refused";
  }
  return heldEntriesClause(code) !== null ? refusalHistory(code) : `Refused: ${inLine(refusalHistory(code))}`;
}

/** What held or refused the check's buy, when anything did. */
function buyHeld(d: Detail, nothingMoved: boolean): string | null {
  const refused = text(d.intent_refused);
  if (refused !== "") {
    return heldEntriesClause(refused) !== null
      ? `Buy ${inLine(refusalHistory(refused))}`
      : `Buy refused: ${inLine(refusalHistory(refused))}`;
  }
  if (d.reason === "entry" && d.entries_paused === true && nothingMoved) {
    return `Buy ${inLine(d.kill_switch === true ? HELD_BY_KILL_SWITCH : HELD_BY_PAUSE)}`;
  }
  return null;
}

/** A check that bought, sold and held nothing, by what its rules found. */
const QUIET_REASONS: ReadonlyMap<string, string> = new Map([
  ["flat", "Checked: no signal"],
  ["warmup", "Checked: indicators warming up"],
  ["entry", "Checked: buy signal"],
  ["exit", "Checked: sell signal"],
  ["reconciled", "Order outcome reconciled"],
  ["close", "Position closed"],
]);

function tickSummary(d: Detail): string {
  const reason = text(d.reason);
  if (reason === "no_candles") {
    return "No market data to read";
  }
  const stop = quantity(d.stop_qty);
  const sold = quantity(d.exit_qty);
  const bought = quantity(d.entry_qty);
  const held = quantity(d.owned_qty_after);
  const parts: string[] = [];
  if (stop !== null) {
    parts.push(`Stop filled, sold ${stop}`);
  }
  if (sold !== null) {
    parts.push(reason === "close" ? `Closed the position, sold ${sold}` : `Sold ${sold}`);
  }
  if (bought !== null) {
    parts.push(`Bought ${bought}`);
  }
  const hold = buyHeld(d, stop === null && sold === null && bought === null && held === null);
  if (hold !== null) {
    parts.push(hold);
  }
  const metadata = text(d.metadata_refusal);
  if (metadata !== "") {
    parts.push(`Refused by the market's order rules: ${inLine(refusalHistory(metadata))}`);
  }
  const code = text(d.code);
  if (reason === "live_refused" || reason === "live_fenced" || reason === "store_refused") {
    parts.push(refusalWords(code !== "" ? code : reason));
  }
  if (parts.length === 0) {
    parts.push(QUIET_REASONS.get(reason) ?? (reason === "" ? "Checked" : `Checked: ${inLine(refusalHistory(reason))}`));
  }
  if (held !== null) {
    parts.push(`holding ${held}`);
  }
  return parts.join(" · ");
}

/** The row's Detail in plain words. */
export function ledgerDetailSummary(row: ForwardPaperLedgerEvent): string {
  const d = row.detail;
  switch (row.kind) {
    case "arm": {
      const version = text(d.pack_version);
      return version !== "" ? `Paper run started, version ${version}` : "Paper run started";
    }
    case "tick":
      return tickSummary(d);
    case "fill":
      return d.side === "buy" ? "Buy filled" : d.side === "sell" ? "Sell filled" : "Filled";
    case "refusal":
      return refusalWords(text(d.code));
    default:
      return NO_SUMMARY;
  }
}
