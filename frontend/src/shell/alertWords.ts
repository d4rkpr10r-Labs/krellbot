import type { AlertRow } from "../features/operations/client";
import { summarizeAlertKind } from "../features/operations/alertKindLabel";
import { heldEntriesClause, inLine, refusalHistory } from "../features/paper/refusalWords";

/**
 * Run's alerts in plain words (M40.9): what happened, where, and when.
 * Each kind's words say what `src/krellbot/application/alerts.py` raises it
 * for; a kind with no words here reads as its Operations label. The raw
 * id, kind and code stay reachable in `alertTitle` for operators.
 */
const KIND_WORDS: ReadonlyMap<string, string> = new Map([
  ["kill_switch", "Kill switch engaged"],
  ["restore_fence", "Kill switch engaged after a home restore"],
  ["needs_reconcile", "An order's outcome needs checking"],
  ["unresolved_order_aging", "An order is still unresolved after an hour"],
  ["store_fault", "The order store couldn't be read"],
  ["tick_failure", "A scheduled market check failed"],
  ["scheduler_stale", "Market checks are overdue"],
  ["feed_stale", "Market data was out of date at the last check"],
  ["stop_price_unavailable", "The stop rule gave no price for a held position"],
  ["live_refused", "Live trading was refused"],
  ["store_refused", "The order store refused an order"],
  ["intent_refused", "An order was refused"],
  ["metadata_refusal", "The market's order rules refused an order"],
]);

/** Kinds whose code is the refusal's reason, shown in its plain words (`refusalWords`). */
const REFUSAL_KINDS: ReadonlySet<string> = new Set([
  "intent_refused",
  "metadata_refusal",
  "live_refused",
  "store_refused",
]);

/**
 * Conditions that stay true between reads (`alerts._ONGOING_KINDS`): their
 * `last_ts` is the read time, so they are dated from when they began.
 */
const ONGOING_KINDS: ReadonlySet<string> = new Set([
  "scheduler_stale",
  "unresolved_order_aging",
  "feed_stale",
  "stop_price_unavailable",
]);

/** "Market data was out of date at the last check"; a held buy says what held it. */
export function alertHeadline(alert: AlertRow): string {
  const words = KIND_WORDS.get(alert.kind) ?? summarizeAlertKind(alert.kind).label;
  const code = alert.code ?? "";
  if (!REFUSAL_KINDS.has(alert.kind) || code === "") {
    return words;
  }
  if (alert.kind === "intent_refused" && heldEntriesClause(code) !== null) {
    return `Buy ${inLine(refusalHistory(code))}`;
  }
  return `${words}: ${inLine(refusalHistory(code))}`;
}

/** "kraken SOLUSD", or "" when the alert names no market. */
export function alertMarket(alert: AlertRow): string {
  return [alert.venue ?? "", alert.pair ?? ""].filter((part) => part !== "").join(" ");
}

/**
 * Which stamp dates the alert, in epoch seconds, and the words before it:
 * "since" for an ongoing condition, "3 times, last" for a repeated one.
 */
export function alertWhen(alert: AlertRow): { lead: string; seconds: number } {
  if (ONGOING_KINDS.has(alert.kind)) {
    return { lead: "since", seconds: alert.first_ts };
  }
  return { lead: alert.count > 1 ? `${alert.count} times, last` : "", seconds: alert.last_ts };
}

/** The row's title: the raw id, kind and code, for operators. */
export function alertTitle(alert: AlertRow): string {
  const raw = [alert.kind, alert.code ?? ""].filter((part) => part !== "").join(", ");
  return raw === "" ? `Alert ${alert.id}` : `Alert ${alert.id} (${raw})`;
}
