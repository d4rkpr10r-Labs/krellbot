import type { StoredResult } from "./client";

function day(ms: unknown): string | null {
  if (typeof ms !== "number" || !Number.isSafeInteger(ms) || ms < 0 || ms > 253402300799999) return null;
  return new Date(ms).toISOString().slice(0, 10);
}

/** The scored bars can differ from both the submitted range and the current edit. */
export function exactWindow({ legacy_receipt: receipt, trace }: StoredResult) {
  const start = trace[0]?.bar_ts;
  const end = trace.at(-1)?.bar_ts;
  if (
    typeof start !== "number" || typeof end !== "number" || start > end ||
    typeof receipt.from !== "string" || typeof receipt.to !== "string" ||
    day(start) !== receipt.from || day(end) !== receipt.to ||
    ["from_ms", "to_ms", "export_schema"].some(key => Object.hasOwn(receipt, key))
  ) return null;
  return { ...receipt, export_schema: "krellbot.research-window.v1", from_ms: start, to_ms: end };
}

// The server and browser can use different key order and float spelling.
// Compare parsed values, then save precisely the bytes sent by the server.
function sorted(value: unknown) {
  return JSON.stringify(value, (_, v) => v && typeof v === "object" && !Array.isArray(v)
    ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v);
}

export async function checkedExport(response: Response, expected: Record<string, unknown>) {
  if (!response.ok || sorted(await response.clone().json()) !== sorted(expected)) {
    throw new Error("Export failed. Reload the result to check its window and receipt.");
  }
  return response.blob();
}
