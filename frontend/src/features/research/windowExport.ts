import { WINDOW_EXPORT_SCHEMA, type StoredResult } from "./client";

// 9999-12-31T23:59:59.999Z: the last millisecond whose UTC date has four digits, as the server bounds it.
const LAST_MS = 253402300799999;
// The keys a window export adds to the receipt (ADR 0718).
const ADDED_KEYS = ["export_schema", "from_ms", "to_ms"];

export type ScoredWindow = { fromMs: number; toMs: number };

function isStamp(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= LAST_MS;
}

function utcDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/**
 * The opens of the first and last bars the loaded result's run scored, as a
 * window export states them; `null` when the loaded result cannot have one.
 * The bars can differ from the range the run asked for and from the form.
 */
export function scoredWindow({ legacy_receipt: receipt, trace }: StoredResult): ScoredWindow | null {
  if (receipt === null || typeof receipt !== "object" || !Array.isArray(trace) || trace.length === 0) {
    return null;
  }
  const fromMs = trace[0]?.bar_ts;
  const toMs = trace[trace.length - 1]?.bar_ts;
  if (!isStamp(fromMs) || !isStamp(toMs) || fromMs > toMs) {
    return null;
  }
  if (receipt.from !== utcDay(fromMs) || receipt.to !== utcDay(toMs)) {
    return null;
  }
  return ADDED_KEYS.some((key) => Object.hasOwn(receipt, key)) ? null : { fromMs, toMs };
}

/** What the window export of the loaded result holds: its receipt with the scored window added. */
export function windowDocument(result: StoredResult, window: ScoredWindow): Record<string, unknown> {
  return { ...result.legacy_receipt, export_schema: WINDOW_EXPORT_SCHEMA, from_ms: window.fromMs, to_ms: window.toMs };
}

// The server writes keys in sorted order and numbers in Python's spelling, so
// parsed values are compared; the file saved is still the server's own bytes.
function sortedJson(value: unknown): string {
  return JSON.stringify(value, (_key, item: unknown) =>
    item !== null && typeof item === "object" && !Array.isArray(item)
      ? Object.fromEntries(Object.keys(item).sort().map((key) => [key, (item as Record<string, unknown>)[key]]))
      : item,
  );
}

/** Whether downloaded JSON text is `expected`, whatever its key order. */
export function sameDocument(text: string, expected: unknown): boolean {
  try {
    return sortedJson(JSON.parse(text)) === sortedJson(expected);
  } catch {
    return false;
  }
}
