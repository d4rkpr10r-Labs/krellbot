/**
 * The watch step's plain words (M39.13). Every value is quoted from an
 * engine read: decimal strings are never reformatted or recomputed, and the
 * paper label comes from the read's own `mode` field, never from this file.
 */
import type { FleetArmedDeployment, FleetArmedView, PaperChart, PaperPosition } from "../paper/client";

/** One row per armed paper record, as `GET /api/v1/paper/fleet` lists them. */
export function paperRunsGoing(view: FleetArmedView): FleetArmedDeployment[] {
  return view.deployments.filter((row) => row.mode === "paper");
}

/** The engine's paper label: only a read whose `mode` is "paper" carries it. */
export function isPaperLabel(mode: unknown): boolean {
  return mode === "paper";
}

/** The pair's quote asset, split the way the paper engine and the Advanced panel split it. */
export function quoteAssetOf(pair: string): string {
  if (pair === "") {
    return "";
  }
  if (pair.includes("-")) {
    const parts = pair.split("-");
    if (parts.length === 2 && parts[0] !== "" && parts[1] !== "") {
      return parts[1];
    }
  }
  for (const quote of ["USDT", "USDC", "USD"] as const) {
    if (pair.endsWith(quote) && pair.length > quote.length) {
      return quote;
    }
  }
  return pair.length >= 3 ? pair.slice(-3) : "";
}

function withQuote(amount: string, pair: string): string {
  const quote = quoteAssetOf(pair);
  return quote !== "" ? `${amount} ${quote}` : amount;
}

export function entriesText(paused: boolean): string {
  return paused ? "Paused. Selling and the stop keep working." : "On";
}

/** The owned position and pretend cash, quoted from `GET /api/v1/paper/position`. */
export function positionText(position: PaperPosition): string {
  const pair = position.pair ?? "";
  const cash = typeof position.free_cash === "string" ? withQuote(position.free_cash, pair) : null;
  const held = (position.holdings ?? []).map((row) => `${row.qty} ${row.symbol}`);
  if (held.length > 0) {
    const holding = `Holding ${held.join(", ")}`;
    return cash !== null ? `${holding}, with ${cash} of pretend cash left` : holding;
  }
  return cash !== null ? `No open position. ${cash} of pretend cash.` : "No open position.";
}

/** The engine's P&L at the run's last simulated trade (`GET /api/v1/paper/chart`). */
export function pnlText(chart: PaperChart, pair: string): string {
  const last = chart.pnl.at(-1);
  if (last === undefined) {
    return "No simulated trades yet, so there is no P&L.";
  }
  return `${withQuote(last.value, pair)} at the last simulated trade`;
}

/** A market check time from the engine, in milliseconds since 1970, as local time. */
export function checkTimeText(epochMs: number): string {
  return new Date(epochMs).toLocaleString();
}
