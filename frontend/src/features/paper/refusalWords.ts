/**
 * Plain words for the refusal codes a paper run records (M39.33).
 *
 * Paper status's daily loss limit sentence, the fleet's Result, Paper runs'
 * Last refusal and Result, and the Operations journal's held-buy line all
 * read their words here, so one code never reads two ways. The exact code
 * stays reachable for operators in a `title`; it is never the visible text.
 */

/** Why new buys were held, for the middle of a sentence. */
const HELD_REASONS: Readonly<Record<string, string>> = {
  daily_loss_limit: "today's loss reached the limit",
  loss_limit_unavailable: "today's loss can't be worked out",
};

/** A code with no plain words yet, as words: "insufficient_cash" → "insufficient cash". */
function humanise(code: string): string {
  const words = code.split("_").filter((part) => part !== "").join(" ");
  return words === "" ? "refused" : words;
}

/** The reason a code names, for the middle of a line: "today's loss reached the limit". */
export function refusalReason(code: string): string {
  return HELD_REASONS[code] ?? humanise(code);
}

export type RefusalContext = {
  /** The daily loss limit, e.g. "50% of starting cash (500)", when known. */
  limit?: string | null;
  /** Why today's loss can't be worked out, when known. */
  reason?: string | null;
};

/** Paper status's sentence for a refusal code. */
export function refusalSentence(code: string, context: RefusalContext = {}): string {
  if (code === "daily_loss_limit") {
    const limit = context.limit ? ` of ${context.limit}` : "";
    return `New buys held until 00:00 UTC: ${HELD_REASONS[code]}${limit}. Exits and stops keep running.`;
  }
  if (code === "loss_limit_unavailable") {
    const reason = context.reason ? ` (${context.reason})` : "";
    return `New buys held: ${HELD_REASONS[code]}${reason}. Exits and stops keep running.`;
  }
  const words = humanise(code);
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}.`;
}

/**
 * A served run or fleet summary ("15 ticks, last refusal daily_loss_limit")
 * with its refusal code in plain words: the whole `sentence`, or the
 * `reason` alone where the summary goes on after it. Anything else in the
 * summary stays as served.
 */
export function summaryWithPlainRefusal(
  summary: string,
  code: string | null,
  form: "sentence" | "reason",
): string {
  if (code === null || code === "") {
    return summary;
  }
  const served = `last refusal ${code}`;
  const at = summary.indexOf(served);
  const end = at + served.length;
  if (at < 0 || (end < summary.length && summary[end] !== ",")) {
    return summary;
  }
  const words = form === "sentence" ? refusalSentence(code) : refusalReason(code);
  return `${summary.slice(0, at)}last refusal: ${words}${summary.slice(end)}`;
}
