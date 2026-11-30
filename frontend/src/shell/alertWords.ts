import { plainTimeFromSeconds, type PlainTime } from "../components/format/timeFormat";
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
  ["metadata_refusal", "The market's trading rules couldn't be used"],
]);

/** Kinds whose code is the refusal's reason, shown in its plain words (`refusalWords`). */
const REFUSAL_KINDS: ReadonlySet<string> = new Set([
  "intent_refused",
  "metadata_refusal",
  "live_refused",
  "store_refused",
]);

/**
 * Kinds dated by their own `first_ts`, with the words before it, as
 * `application/alerts.py` stamps them:
 * - `feed_stale`: the tick that first read a stale candle, until a fresh one;
 * - `unresolved_order_aging`: the order's first stamp, while it is unresolved;
 * - `scheduler_stale`: the venue's last tick (its `last_ts` is the read time);
 * - `stop_price_unavailable`: the first tick that found no stop price; it
 *   stays listed after it ends, so it is never "since".
 * Every other kind is dated by its latest occurrence (`last_ts`).
 */
const FIRST_SEEN_WORDS: ReadonlyMap<string, string> = new Map([
  ["feed_stale", "since"],
  ["unresolved_order_aging", "since"],
  ["scheduler_stale", "last check"],
  ["stop_price_unavailable", "first"],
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
 * the kind's own words for a first-seen stamp ("since", "last check",
 * "first"), else "3 times, last" for a repeated alert.
 */
export function alertWhen(alert: AlertRow): { lead: string; seconds: number } {
  const firstSeen = FIRST_SEEN_WORDS.get(alert.kind);
  if (firstSeen !== undefined) {
    return { lead: firstSeen, seconds: alert.first_ts };
  }
  return { lead: alert.count > 1 ? `${alert.count} times, last` : "", seconds: alert.last_ts };
}

/**
 * When, in words, with the local time apart so a screen can give it its
 * exact stamp: lead "since" and the time, or, for an alert with no stamp,
 * "3 times" (or nothing) and no time.
 */
export function alertWhenWords(alert: AlertRow): { lead: string; time: PlainTime } {
  const when = alertWhen(alert);
  const time = plainTimeFromSeconds(when.seconds);
  if (time.iso === null) {
    return { lead: alert.count > 1 ? `${alert.count} times` : "", time };
  }
  return { lead: when.lead, time };
}

/** "since Nov 29, 9:31 AM", "3 times", or "" when there is nothing to say. */
export function alertWhenText(alert: AlertRow): string {
  const { lead, time } = alertWhenWords(alert);
  return [lead, time.iso !== null ? time.text : ""].filter((part) => part !== "").join(" ");
}

/** The row's title: the raw id, kind and code, for operators. */
export function alertTitle(alert: AlertRow): string {
  const raw = [alert.kind, alert.code ?? ""].filter((part) => part !== "").join(", ");
  return raw === "" ? `Alert ${alert.id}` : `Alert ${alert.id} (${raw})`;
}
