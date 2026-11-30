/**
 * The watch step's plain words (M39.13). Every value comes from an engine
 * read and is never recomputed. The screen rounds it for display only
 * (M39.41, `components/format`): a quantity only past 8 places, and pretend
 * cash and P&L to the quote's cents; with `exact` each sentence quotes the
 * wire text, for a `title`. The paper label comes from the read's own
 * `mode` field, never from this file.
 */
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperChart,
  PaperDailyLossLimit,
  PaperPosition,
  PaperStatusSelect,
} from "../paper/client";
import { formatMoney, formatQuantity, isUnderText } from "../../components/format/decimalFormat";
import { lossLimitHoldText, type LossLimitHold } from "../paper/entriesHold";
import { heldEntriesClause } from "../paper/refusalWords";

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

/** Why new buys are held, after "held", in the refusal-words module's live words. */
function heldWhy(hold: LossLimitHold): string {
  return heldEntriesClause(hold) ?? "";
}

const KEEP_WORKING = "Selling and the stop keep working.";

/**
 * The watch step's "New buys" value (M39.36): on, paused, held by the
 * daily loss limit, or both. The hold comes from the engine's
 * daily-loss-limit read (`../paper/entriesHold`).
 */
export function entriesText(paused: boolean, hold: LossLimitHold | null = null): string {
  if (hold === null) {
    return paused ? `Paused. ${KEEP_WORKING}` : "On";
  }
  return paused ? `Paused, and held ${heldWhy(hold)}. ${KEEP_WORKING}` : `Held ${heldWhy(hold)}. ${KEEP_WORKING}`;
}

/** The runs list's short form: "New buys on", "New buys held until 00:00 UTC (daily loss limit)", … */
export function runEntriesText(paused: boolean, hold: LossLimitHold | null = null): string {
  if (hold === null) {
    return paused ? "New buys paused" : "New buys on";
  }
  return paused ? `New buys paused and held ${heldWhy(hold)}` : lossLimitHoldText(hold);
}

/**
 * The armed strategy's label from the engine's drafts read
 * (`GET /api/v1/strategies/drafts`): the newest runnable revision of the
 * strategy whose id is the armed `pack_id` and that trades this market.
 * Null when no saved strategy names it (for example an imported pack).
 */
export function engineStrategyLabel(
  strategies: readonly PaperArmDraftSummary[] | null | undefined,
  packId: string | null,
  market: PaperStatusSelect,
): string | null {
  if (!strategies || packId === null || packId === "") {
    return null;
  }
  const row = strategies.find(
    (draft) =>
      draft.strategy_id === packId &&
      (draft.markets !== undefined && draft.markets.length > 0
        ? draft.markets.some((m) => m.venue === market.venue && m.pair === market.pair)
        : draft.pair === market.pair),
  );
  return row !== undefined && row.label !== "" ? row.label : null;
}

/** The engine's daily loss limit for the watch step, quoted from its read. */
export function engineLossLimitText(read: PaperDailyLossLimit): string {
  const pct = read.daily_loss_limit_pct ?? null;
  return pct !== null
    ? `${pct}%, set on this run. New buys stop for the day once today's losses reach it.`
    : "Off. New buys are never held for a daily loss.";
}

/** How a sentence shows the engine's numbers: rounded for the screen, or the exact wire text. */
export type FactWording = { exact?: boolean };

/** The owned position and pretend cash, from `GET /api/v1/paper/position`. */
export function positionText(position: PaperPosition, { exact = false }: FactWording = {}): string {
  const pair = position.pair ?? "";
  const cash =
    typeof position.free_cash === "string"
      ? ((exact ? null : formatMoney(position.free_cash, quoteAssetOf(pair))) ?? withQuote(position.free_cash, pair))
      : null;
  const held = (position.holdings ?? []).map(
    (row) => `${exact ? row.qty : (formatQuantity(row.qty) ?? row.qty)} ${row.symbol}`,
  );
  if (held.length > 0) {
    const holding = `Holding ${held.join(", ")}`;
    return cash !== null ? `${holding}, with ${cash} of pretend cash left` : holding;
  }
  if (cash === null) {
    return "No open position.";
  }
  // The cash opens its own sentence: "Under 0.01 USD of pretend cash."
  const opening = isUnderText(cash) ? `U${cash.slice(1)}` : cash;
  return `No open position. ${opening} of pretend cash.`;
}

/**
 * The engine's P&L at the run's last simulated trade (`GET /api/v1/paper/chart`),
 * in the quote's cents. A P&L under a cent keeps its sign in words: "A loss
 * under 0.01 USD …" or "A gain under 0.01 USD …".
 */
export function pnlText(chart: PaperChart, pair: string, { exact = false }: FactWording = {}): string {
  const last = chart.pnl.at(-1);
  if (last === undefined) {
    return "No simulated trades yet, so there is no P&L.";
  }
  const shown = exact ? null : formatMoney(last.value, quoteAssetOf(pair));
  if (shown !== null && isUnderText(shown)) {
    return `${last.value.trim().startsWith("-") ? "A loss" : "A gain"} ${shown} at the last simulated trade`;
  }
  return `${shown ?? withQuote(last.value, pair)} at the last simulated trade`;
}

/** The exact sentence for a `title`, when the rounded one on screen differs. */
export function exactWording(shown: string, exact: string): string | undefined {
  return shown === exact ? undefined : exact;
}

/** A market check time from the engine, in milliseconds since 1970, as local time. */
export function checkTimeText(epochMs: number): string {
  return new Date(epochMs).toLocaleString();
}
