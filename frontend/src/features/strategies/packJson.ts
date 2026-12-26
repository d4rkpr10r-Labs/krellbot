/** Read in place of JSON.parse where the owner's own strategy text comes in (ADR 0720). */

/** Text that names one field twice in the same object, such as two `max_loss` values. */
export class RepeatedField extends Error {
  constructor() {
    super("The same field appears twice");
    this.name = "RepeatedField";
  }
}

export const REPEATED_FIELD = "The same field appears twice. Keep one value for each field, then save.";
export const REPEATED_FIELD_IN_FILE =
  "The same field appears twice in this file. Keep one value for each field, then choose the file again.";
/** A saved revision is never changed: the owner fixes the text in the editor and saves it again. */
export const REPEATED_FIELD_IN_REVISION =
  "The same field appears twice in this saved revision. Keep one value for each field, then save a new revision.";

/** Text holding a number JSON.parse reads as Infinity or -Infinity, such as `1e400` (ADR 1117). */
export class NumberTooLarge extends Error {
  constructor() {
    super("A number is too large to read");
    this.name = "NumberTooLarge";
  }
}

export const NUMBER_TOO_LARGE = "A number is too large to read. Use a smaller number, then save.";
export const NUMBER_TOO_LARGE_IN_REVISION =
  "A number in this saved revision is too large to read. Use a smaller number, then save a new revision.";

/**
 * {@link parsePackJson} for words that state a strategy's terms (ADR 1117): it also throws
 * {@link NumberTooLarge} for a number JSON.parse reads as Infinity, which no review can
 * state and which the Editor's Save sends as `null`. A repeated field is named first.
 * Every finite number reads as JSON.parse reads it: `-0`, a long decimal or an integer
 * past 2^53 is the float64 the engine runs.
 */
export function parsePackTerms(text: string): unknown {
  const value = parsePackJson(text);
  if (holdsInfinity(value)) throw new NumberTooLarge();
  return value;
}

/**
 * `JSON.parse(text)`, except that text naming one field twice in an object throws
 * {@link RepeatedField} instead of keeping only the last value, as the workstation's
 * reader for strategy files does. An escaped spelling such as `"max_\u006coss"` is
 * the same field. Separate objects may use the same names.
 */
export function parsePackJson(text: string): unknown {
  const value: unknown = JSON.parse(text);
  // Valid JSON writes one colon outside strings for each field. Parsing keeps one value
  // per name in an object, so a repeated name leaves fewer fields than colons.
  if (fieldCount(value) !== colonCount(text)) throw new RepeatedField();
  return value;
}

/** Whether `text` is valid JSON that names one field twice in the same object. */
export function repeatsAField(text: string): boolean {
  try {
    parsePackJson(text);
    return false;
  } catch (cause) {
    return cause instanceof RepeatedField;
  }
}

function colonCount(text: string): number {
  let colons = 0;
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text.charCodeAt(i);
    if (quoted) {
      if (char === 0x5c) i++; // A backslash escapes the next character, a quote included.
      else if (char === 0x22) quoted = false;
    } else if (char === 0x22) quoted = true;
    else if (char === 0x3a) colons++;
  }
  return colons;
}

/** The fields of every object in `value`, walked without recursion so any depth JSON.parse reads is counted. */
function fieldCount(value: unknown): number {
  let fields = 0;
  const pending: unknown[] = [value];
  while (pending.length > 0) {
    const item = pending.pop();
    if (typeof item !== "object" || item === null) continue;
    const children = Array.isArray(item) ? item : Object.values(item);
    if (!Array.isArray(item)) fields += children.length;
    for (const child of children) pending.push(child);
  }
  return fields;
}

/** Whether `value` holds Infinity or -Infinity at any depth, walked as {@link fieldCount} walks. */
function holdsInfinity(value: unknown): boolean {
  const pending: unknown[] = [value];
  while (pending.length > 0) {
    const item = pending.pop();
    if (typeof item === "number") {
      if (!Number.isFinite(item)) return true;
    } else if (typeof item === "object" && item !== null) {
      for (const child of Array.isArray(item) ? item : Object.values(item)) pending.push(child);
    }
  }
  return false;
}
