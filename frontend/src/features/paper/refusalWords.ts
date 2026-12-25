/**
 * Plain words for the refusal codes a paper run records (M39.33), in three
 * forms:
 * - `refusalSentence`: Paper status's present sentence, for the live state
 *   of a running strategy only;
 * - `refusalEntries`: the short live label beside every entries display
 *   (M39.36): "New buys held until 00:00 UTC (daily loss limit)", for a
 *   code that holds new buys now (`../paper/entriesHold`);
 * - `refusalHistory`: a short reason that holds in any tense, wherever the
 *   refusal is history (Paper runs, the fleet's Result, the journal). It
 *   never says the hold is still on.
 *
 * Every place reads its words here, so one code never reads two ways. An
 * unknown code is humanised in both forms. The exact code stays reachable
 * for operators in a `title`; it is never the visible text.
 */

/** Why new buys are held now, for the middle of Paper status's sentence. */
const HELD_NOW: Readonly<Record<string, string>> = {
  daily_loss_limit: "today's loss reached the limit",
  loss_limit_unavailable: "today's loss can't be worked out",
};

/**
 * When a live hold ends and why, after "held", for entries displays: the
 * daily loss limit's own short name, or the present reason in brackets.
 */
const HELD_ENTRIES: ReadonlyMap<string, string> = new Map([
  ["daily_loss_limit", "until 00:00 UTC (daily loss limit)"],
  ["loss_limit_unavailable", `(${HELD_NOW.loss_limit_unavailable})`],
  ["strategy_file_unreadable", "(the strategy file can't be read)"],
  ["strategy_rules_unavailable", "(the strategy's rules can't be read)"],
]);

/** What held a buy, in any tense: "Held: <reason>". A Map, so no code can name an inherited key. */
const HELD_THEN: ReadonlyMap<string, string> = new Map([
  ["daily_loss_limit", "Held: today's loss reached the limit"],
  ["loss_limit_unavailable", "Held: the day's loss couldn't be worked out"],
  // A paper run whose strategy file can't be read sells by the rules it started with, not by an edit made before the
  // file was lost. Putting the file back resumes buys; where it can't go back (a moved or restored home), so does a new start.
  ["strategy_file_unreadable", "Held: the strategy file couldn't be read, so the run follows the rules it started with, not any edit since; put the file back, or stop and start the run, to buy again"],
  // Neither the file nor the copy saved when the run started could be read: no candle is read for the run, so nothing checks its stop.
  ["strategy_rules_unavailable", "Held: the strategy file and its saved copy couldn't be read; until the file is back, Krellbot can't check this position's stop"],
]);

/** A buy the pause held, in any tense. Not a refusal code: the tick says new buys were paused. */
export const HELD_BY_PAUSE = "Held: new buys were paused";

/** A buy the kill switch held, in any tense. */
export const HELD_BY_KILL_SWITCH = "Held: the kill switch was engaged";

/** A code with no plain words yet, as words: "insufficient_cash" → "Insufficient cash". */
function humanise(code: string): string {
  const words = code.split("_").filter((part) => part !== "").join(" ");
  const text = words === "" ? "refused" : words;
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
}

/** Words that start a sentence, for the middle of a line: "Held: …" → "held: …". */
export function inLine(words: string): string {
  return `${words.charAt(0).toLowerCase()}${words.slice(1)}`;
}

/**
 * After "held", for a live entries display: "until 00:00 UTC (daily loss
 * limit)". Null for a code that holds no new buys.
 */
export function heldEntriesClause(code: string): string | null {
  return HELD_ENTRIES.get(code) ?? null;
}

/**
 * The live entries label for a code that holds new buys now: "New buys held
 * until 00:00 UTC (daily loss limit)". Null for any other code.
 */
export function refusalEntries(code: string): string | null {
  const clause = heldEntriesClause(code);
  return clause === null ? null : `New buys held ${clause}`;
}

/** What held the buy, in any tense: "Held: today's loss reached the limit". */
export function refusalHistory(code: string): string {
  return HELD_THEN.get(code) ?? humanise(code);
}

export type RefusalContext = {
  /** The daily loss limit, e.g. "50% of starting cash (500)", when known. */
  limit?: string | null;
  /** Why today's loss can't be worked out, when known. */
  reason?: string | null;
};

/** Paper status's present sentence for a refusal code: the live state only. */
export function refusalSentence(code: string, context: RefusalContext = {}): string {
  if (code === "daily_loss_limit") {
    const limit = context.limit ? ` of ${context.limit}` : "";
    return `New buys held until 00:00 UTC: ${HELD_NOW[code]}${limit}. Exits and stops keep running.`;
  }
  if (code === "loss_limit_unavailable") {
    const reason = context.reason ? ` (${context.reason})` : "";
    return `New buys held: ${HELD_NOW[code]}${reason}. Exits and stops keep running.`;
  }
  return `${humanise(code)}.`;
}

/**
 * A served run or fleet summary ("15 ticks, last refusal daily_loss_limit")
 * with its refusal code as the short reason. A held buy reads "last buy
 * held: today's loss reached the limit"; any other code "last refusal:
 * insufficient cash". Anything else in the summary stays as served.
 */
export function summaryWithPlainRefusal(summary: string, code: string | null): string {
  if (code === null || code === "") {
    return summary;
  }
  const served = `last refusal ${code}`;
  const at = summary.indexOf(served);
  const end = at + served.length;
  if (at < 0 || (end < summary.length && summary[end] !== ",")) {
    return summary;
  }
  const history = inLine(refusalHistory(code));
  const clause = HELD_THEN.has(code) ? `last buy ${history}` : `last refusal: ${history}`;
  return `${summary.slice(0, at)}${clause}${summary.slice(end)}`;
}
