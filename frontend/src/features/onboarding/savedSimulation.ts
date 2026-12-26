/*
 * Reading a saved engine answer (docs/offline-examples.md): the ETH stop example and the starters'
 * example runs check their saved files with these before a sentence describes them.
 */

export type Raw = Record<string, unknown> | null | undefined;

const PLAIN = /^(-?)(\d{1,20})(?:\.(\d{1,30}))?$/;

/**
 * A plain decimal as an integer of 10^-30 units, so amounts compare and add exactly, never as floats.
 * A minus sign is refused unless the amount may be negative.
 */
export function units(value: unknown, signed = false): bigint | null {
  const match = typeof value === "string" ? PLAIN.exec(value) : null;
  if (!match || (match[1] && !signed)) return null;
  const magnitude = BigInt(match[2] + (match[3] ?? "").padEnd(30, "0"));
  return match[1] ? -magnitude : magnitude;
}

export const isCount = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0;
export const isText = (value: unknown): value is string => typeof value === "string" && value.length > 0;

/** Basis points as a percentage with two places, in whole numbers only. */
export const percent = (bps: number) => `${Math.trunc(bps / 100)}.${String(bps % 100).padStart(2, "0")}%`;
