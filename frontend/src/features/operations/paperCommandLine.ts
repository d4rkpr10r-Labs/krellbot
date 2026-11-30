import { formatPrice } from "../../components/format/decimalFormat";
import type { JournalRecordRow } from "./client";

/**
 * The Operations journal line for a paper command's receipt (M39.37), in
 * plain words: "Stopped BTC/USD on Kraken (paper)", "Raise stop refused:
 * this run holds nothing (ETH/USD on Coinbase)". A command Krell or an MCP
 * client gave says so first ("Krell: …"). Only the receipt's own fields are
 * read; an unknown command or code is put into words, never shown raw.
 */

/** How the paper venues are named on screen; any other name is shown as the journal holds it. */
const VENUE_NAMES: ReadonlyMap<string, string> = new Map([
  ["kraken", "Kraken"],
  ["coinbase", "Coinbase"],
  ["binance", "Binance"],
  ["gate", "Gate"],
  ["pionex", "Pionex"],
  ["okx", "OKX"],
  ["bybit", "Bybit"],
  ["kucoin", "KuCoin"],
  ["ourbit", "Ourbit"],
  ["toobit", "Toobit"],
  ["xt", "XT"],
  ["mexc", "MEXC"],
  ["deepcoin", "Deepcoin"],
  ["lbank", "LBank"],
  ["bitget", "Bitget"],
  ["htx", "HTX"],
  ["btcc", "BTCC"],
  ["cryptocom", "Crypto.com"],
]);

/** What each command is called when it is refused or changed nothing. */
const COMMAND_NAMES: ReadonlyMap<string, string> = new Map([
  ["disarm", "Stop"],
  ["pause_entries", "Pause"],
  ["resume_entries", "Resume"],
  ["raise_stop", "Raise stop"],
  ["set_daily_loss_limit", "Loss limit"],
]);

/** Why a paper command was refused, in words that hold in any tense. */
const REFUSED_BECAUSE: ReadonlyMap<string, string> = new Map([
  ["not_armed", "nothing was running there"],
  ["stored_mode_not_paper", "that run is not on paper"],
  ["invalid_request", "another command was changing the run"],
  ["config_busy", "another command was changing the run"],
  ["no_resting_stop", "this run holds nothing"],
  ["invalid_stop", "the new stop was not above the current stop, or not below the price"],
  ["tick_running", "a check was running for this market"],
  ["stop_not_applied", "the stop didn't move"],
  ["invalid_loss_limit", "the limit must be a percent above 0 and at most 100"],
  ["starting_cash_unknown", "the run has no starting cash to take a percent of"],
]);

const PAIR_SHAPE = /^[A-Za-z0-9]{2,24}(?:[-/_][A-Za-z0-9]{2,12})?$/;
const PLAIN_DECIMAL = /^\d+(?:\.\d+)?$/;

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** "insufficient_cash" → "insufficient cash". */
function words(code: string): string {
  return code.split("_").filter((part) => part !== "").join(" ");
}

/** A pair as base/quote, split the way the paper engine splits it: "SOLUSD" → "SOL/USD", "XBTUSD" → "BTC/USD". */
export function plainPair(pair: string): string {
  if (!PAIR_SHAPE.test(pair)) {
    return "";
  }
  let base = "";
  let quote = "";
  const separated = /^([A-Za-z0-9]+)[-/_]([A-Za-z0-9]+)$/.exec(pair);
  if (separated !== null) {
    [, base, quote] = separated;
  } else {
    const stable = ["USDT", "USDC", "USD"].find((q) => pair.endsWith(q) && pair.length > q.length);
    if (stable !== undefined) {
      base = pair.slice(0, -stable.length);
      quote = stable;
    } else if (pair.length >= 6) {
      base = pair.slice(0, -3);
      quote = pair.slice(-3);
    } else {
      return pair;
    }
  }
  return `${base === "XBT" ? "BTC" : base}/${quote}`;
}

/** "BTC/USD on Kraken", or as much of it as the receipt names. */
function market(venue: string, pair: string): string {
  const shownPair = plainPair(pair);
  const shownVenue = VENUE_NAMES.get(venue) ?? venue;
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
  if (actor.startsWith("mcp:")) {
    const client = actor.slice(4);
    return client ? `MCP client ${client}: ` : "MCP client: ";
  }
  return "";
}

/** The line for a command that went through. */
function applied(command: string, d: Record<string, unknown>, where: string, quote: string): string | null {
  switch (command) {
    case "disarm":
      return `Stopped ${where}`;
    case "pause_entries":
      return `Paused new buys on ${where}`;
    case "resume_entries":
      return `Resumed new buys on ${where}`;
    case "raise_stop": {
      const to = price(d.to, quote);
      const from = price(d.from, quote);
      if (to === null) {
        return `Raised the stop on ${where}`;
      }
      return `Raised the stop on ${where} to ${to}${from !== null ? ` (was ${from})` : ""}`;
    }
    case "set_daily_loss_limit": {
      const to = percent(d.to);
      return to === null ? `Loss limit turned off on ${where}` : `Loss limit set to ${to} on ${where}`;
    }
    default:
      return null;
  }
}

/** The line for a command that changed nothing. */
function unchanged(command: string, d: Record<string, unknown>, where: string): string {
  switch (command) {
    case "pause_entries":
      return `Pause changed nothing: new buys were already paused on ${where}`;
    case "resume_entries":
      return `Resume changed nothing: new buys were already allowed on ${where}`;
    case "set_daily_loss_limit": {
      const now = percent(d.to);
      return `Loss limit changed nothing: it was already ${now ?? "off"} on ${where}`;
    }
    default:
      return `${COMMAND_NAMES.get(command) ?? words(command)} changed nothing on ${where}`;
  }
}

/** The journal line for a `paper_command` receipt; null for any other record. */
export function paperCommandLine(row: JournalRecordRow): string | null {
  if (row.kind !== "paper_command" || row.detail === null || typeof row.detail !== "object" || Array.isArray(row.detail)) {
    return null;
  }
  const d = row.detail as Record<string, unknown>;
  const command = text(d.command);
  if (command === "") {
    return null;
  }
  const pair = text(d.pair);
  const where = market(text(d.venue) || row.venue, pair);
  const quote = plainPair(pair).split("/")[1] ?? "";
  const mode = text(d.mode) === "live" ? "live" : "paper";
  const outcome = text(d.outcome);
  const who = by(text(d.actor));
  if (outcome === "refused") {
    const code = text(d.code);
    const why = REFUSED_BECAUSE.get(code) ?? (code ? words(code) : "no reason recorded");
    return `${who}${COMMAND_NAMES.get(command) ?? words(command)} refused: ${why} (${where})`;
  }
  if (outcome === "unchanged") {
    return `${who}${unchanged(command, d, where)} (${mode})`;
  }
  const line = applied(command, d, where, quote);
  return line === null ? null : `${who}${line} (${mode})`;
}
