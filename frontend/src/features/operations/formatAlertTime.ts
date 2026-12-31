import type { AlertRow } from "./client";

// These file-backed alerts use zero for unknown times. Other kinds may
// legitimately report the Unix epoch.
const UNDATED_AT_ZERO = new Set([
  "license_cache_broken",
  "tick_failure",
  "pack_file_skipped",
  "config_unreadable",
  "run_record_unreadable",
  "journal_unreadable",
]);

export function formatAlertTime(alert: AlertRow, field: "first_ts" | "last_ts"): string {
  const seconds = alert[field];
  // Stop holds date only the first observation from the file. The last
  // observation uses the current clock.
  const heldWrite = alert.kind === "stop_cancel_held" && field === "first_ts";
  if (seconds === 0 && (heldWrite || UNDATED_AT_ZERO.has(alert.kind))) return "—";
  if (!Number.isFinite(seconds)) return "—";
  const ms = seconds * 1000;
  // Outside the ECMAScript Date range, toISOString would abort the whole panel.
  if (!Number.isFinite(ms) || Math.abs(ms) > 8.64e15) return "—";
  return new Date(ms).toISOString().replace("T", " ").slice(0, 19);
}
