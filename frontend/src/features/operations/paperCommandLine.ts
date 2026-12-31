import { formatPrice } from "../../components/format/decimalFormat";
import { formatVenueName, humanPair, plainPair } from "../../components/format/marketName";
import type { JournalRecordRow } from "./client";

/**
 * The Operations journal line for a paper command's receipt (M39.37), in
 * plain words: "Stopped BTC/USD on Kraken (paper)", "Raise stop refused:
 * this run holds nothing (ETH/USD on Coinbase, paper)". A command Krell, an
 * MCP client or a signed TradingView alert gave says so first ("Krell: …",
 * "TradingView alert: …"). Only the receipt's own fields are read. A command,
 * outcome or code the screen doesn't know is put into plain, generic words:
 * never the record's raw JSON, and never "done" when the receipt doesn't say
 * it was. The exact fields are in the row's title (`paperCommandTitle`).
 */

/** What each command is called when it is refused, changed nothing, or its outcome is unknown. */
const COMMAND_NAMES: ReadonlyMap<string, string> = new Map([
  ["disarm", "Stop"],
  ["pause_entries", "Pause"],
  ["resume_entries", "Resume"],
  ["raise_stop", "Raise stop"],
  ["set_daily_loss_limit", "Loss limit"],
  ["undo_arm", "Undo arm"],
]);

/** Why a paper command was refused, in words that hold in any tense. */
const REFUSED_BECAUSE: ReadonlyMap<string, string> = new Map([
  ["not_armed", "nothing was running there"],
  ["stored_mode_not_paper", "that run is not on paper"],
  ["stored_mode_not_live", "this record does not identify a live run"],
  ["armed_again", "the run changed before it could be stopped"],
  ["live_state_needs_newer_build", "this build cannot manage the saved live state"],
  ["invalid_request", "another command was changing the run"],
  ["config_busy", "another command was changing the run"],
  ["no_resting_stop", "this run holds nothing"],
  ["invalid_stop", "the new stop must be above the current stop and below the price"],
  ["tick_running", "a check was running for this market"],
  ["stop_not_applied", "the stop didn't move"],
  ["invalid_loss_limit", "the limit must be a percent above 0 and at most 100"],
  ["starting_cash_unknown", "the run has no starting cash to take a percent of"],
]);

/** Why an agent's new arm was refused and undone. */
const UNDONE_BECAUSE: ReadonlyMap<string, string> = new Map([
  ["agent_limit_risk_cap", "over the agents' risk cap"],
  ["agent_limit_balance", "over the agents' paper balance limit"],
  ["agent_limit_venue", "a venue agents may not use"],
  ["agent_limit_pair", "a pair agents may not use"],
  ["agent_limit_daily_loss_required", "agents need a daily loss limit"],
  ["agent_limit_max_arms", "agents already run as many strategies as allowed"],
  ["agent_arm_unverified", "the arm could not be checked"],
  ["user_policy_invalid", "the agent settings could not be read"],
]);

const PLAIN_DECIMAL = /^\d+(?:\.\d+)?$/;
const PLAIN_CODE = /^[a-z0-9_]{1,64}$/;

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** "insufficient_cash" → "insufficient cash"; anything but a plain code → "". */
function words(code: string): string {
  return PLAIN_CODE.test(code) ? code.split("_").filter((part) => part !== "").join(" ") : "";
}

function capitalised(line: string): string {
  return `${line.charAt(0).toUpperCase()}${line.slice(1)}`;
}

/**
 * A pair as base/quote, by the one pair rule every screen uses
 * (`components/format/marketName.ts`): "SOLUSD" → "SOL/USD", "XBTUSD" →
 * "BTC/USD"; "" for anything that is not a plain symbol.
 */
export { plainPair };

/**
 * "BTC/USD on Kraken", or as much of it as the receipt names. The pair and
 * the venue go by the names every other screen uses (M41.15): Kraken's
 * `XXBTZUSD` reads "BTC/USD" and `SUIUSD` reads "SUI/USD" here as on Run.
 */
function market(venue: string, pair: string): string {
  const shownPair = humanPair({ venue, pair }) ?? plainPair(pair);
  const shownVenue = formatVenueName(venue);
  if (shownPair && shownVenue) {
    return `${shownPair} on ${shownVenue}`;
  }
  return shownPair || shownVenue || "this market";
}

function percent(value: unknown): string | null {
  const shown = text(value);
  return PLAIN_DECIMAL.test(shown) ? `${shown}%` : null;
}

function price(value: unknown, quote: string): string | null {
  const shown = text(value);
  return shown === "" ? null : formatPrice(shown, quote);
}

/** Who gave the command, before the line; nothing for the person themself. */
function by(actor: string): string {
  if (actor === "krell") {
    return "Krell: ";
  }
  if (actor === "tradingview") {
    return "TradingView alert: ";
  }
  if (actor.startsWith("mcp:")) {
    const client = actor.slice(4);
    return client ? `MCP client ${client}: ` : "MCP client: ";
  }
  return "";
}

function commandName(command: string): string {
  return COMMAND_NAMES.get(command) ?? (capitalised(words(command)) || "Paper command");
}

/** The line for a command that went through. A command the screen doesn't know is named, not described. */
function applied(command: string, d: Record<string, unknown>, where: string, quote: string): string {
  switch (command) {
    case "disarm":
      return `Stopped ${where}`;
    case "pause_entries":
      return `Paused new buys for ${where}`;
    case "resume_entries":
      return `Resumed new buys for ${where}`;
    case "raise_stop": {
      const to = price(d.to, quote);
      const from = price(d.from, quote);
      if (to === null) {
        return `Raised the stop for ${where}`;
      }
      return `Raised the stop for ${where} to ${to}${from !== null ? ` (was ${from})` : ""}`;
    }
    case "set_daily_loss_limit": {
      const to = percent(d.to);
      return to === null ? `Loss limit turned off for ${where}` : `Loss limit set to ${to} for ${where}`;
    }
    case "undo_arm": {
      const why = UNDONE_BECAUSE.get(text(d.refusal_code)) ?? words(text(d.refusal_code));
      return `Arm on ${where} refused${why ? ` (${why})` : ""} and undone`;
    }
    default:
      return `${commandName(command)} on ${where}`;
  }
}

/** The line for a command that changed nothing. */
function unchanged(command: string, d: Record<string, unknown>, where: string): string {
  switch (command) {
    case "pause_entries":
      return `Pause changed nothing: new buys were already paused for ${where}`;
    case "resume_entries":
      return `Resume changed nothing: new buys were already allowed for ${where}`;
    case "set_daily_loss_limit": {
      const now = percent(d.to);
      return `Loss limit changed nothing: it was already ${now ?? "off"} for ${where}`;
    }
    default:
      return `${commandName(command)} changed nothing for ${where}`;
  }
}

/** Why a command was refused; a refused raise names the stop asked for and the one in place when both are known. */
function refusedBecause(command: string, code: string, d: Record<string, unknown>, quote: string): string {
  const why = REFUSED_BECAUSE.get(code) ?? (words(code) || "no reason recorded");
  if (command === "raise_stop" && code === "invalid_stop") {
    const to = price(d.to, quote);
    const from = price(d.from, quote);
    if (to !== null && from !== null) {
      return `${why} (asked ${to}, current ${from})`;
    }
  }
  return why;
}

/** The server's row mode can default to paper even for damaged receipts. */
export function commandMode(row: JournalRecordRow): string {
  const detail = row.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) return "mode unknown";
  const mode = (detail as Record<string, unknown>).mode;
  return mode === "paper" || mode === "live" ? mode : "mode unknown";
}

/** The journal line for a `paper_command` receipt; null for any other record. */
export function paperCommandLine(row: JournalRecordRow): string | null {
  if (row.kind !== "paper_command" || row.detail === null || typeof row.detail !== "object" || Array.isArray(row.detail)) {
    return null;
  }
  const d = row.detail as Record<string, unknown>;
  const command = text(d.command);
  const pair = text(d.pair);
  const where = market(text(d.venue) || row.venue, pair);
  const quote = plainPair(pair).split("/")[1] ?? "";
  const mode = commandMode(row);
  const outcome = text(d.outcome);
  const who = by(text(d.actor));
  if (outcome === "applied") {
    return `${who}${applied(command, d, where, quote)} (${mode})`;
  }
  if (outcome === "unchanged") {
    return `${who}${unchanged(command, d, where)} (${mode})`;
  }
  if (outcome === "refused") {
    return `${who}${commandName(command)} refused: ${refusedBecause(command, text(d.code), d, quote)} (${where}, ${mode})`;
  }
  // An outcome the screen doesn't know, or none: say so, never that it went through.
  return `${who}${commandName(command)}: ${words(outcome) || "outcome not recorded"} (${where}, ${mode})`;
}

/** The receipt's exact command, outcome and code, for the row's title; undefined for any other record. */
export function paperCommandTitle(row: JournalRecordRow): string | undefined {
  if (row.kind !== "paper_command" || row.detail === null || typeof row.detail !== "object" || Array.isArray(row.detail)) {
    return undefined;
  }
  const d = row.detail as Record<string, unknown>;
  const parts = [
    ["command", text(d.command)],
    ["outcome", text(d.outcome)],
    ["code", text(d.code)],
    ["by", text(d.actor)],
  ].filter(([, value]) => PLAIN_CODE.test(value) || /^mcp:[a-z0-9._-]{1,40}$/.test(value));
  return parts.length > 0 ? parts.map(([key, value]) => `${key}: ${value}`).join(" · ") : undefined;
}
