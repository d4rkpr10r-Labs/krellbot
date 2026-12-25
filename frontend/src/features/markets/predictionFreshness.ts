import type { Schedule } from "../paper/PaperContract";
import coverage from "../paper/paperCoverage.json";

type RotationRun = {
  run_id: string;
  last_check_ms: number;
  state: string;
  account: { positions: unknown[]; reserved: string };
};
export type Slot = { nextMs: number; cycleMs: number };

export function hasScheduledWork(run: RotationRun): boolean {
  return run.state === "armed" || run.account.positions.length > 0 || /[1-9]/.test(run.account.reserved);
}

/** Mirror tick_scheduled_predictions. A snapshot describes opportunities, never promises. */
export function rotation(runs: RotationRun[], schedule: Schedule | null, now: number): Map<string, Slot> {
  const slots = new Map<string, Slot>();
  if (schedule?.enabled !== true || schedule.prediction_offline !== false) return slots;
  const { next_tick_ms: first, tick_interval_ms: period, max_prediction_runs: capacity } = schedule;
  if (first === null || !Number.isSafeInteger(first) || first <= now
      || !Number.isSafeInteger(period) || period <= 0 || !Number.isSafeInteger(capacity) || capacity <= 0) return slots;

  const eligible = runs.filter(hasScheduledWork);
  if (eligible.some(run => !Number.isSafeInteger(run.last_check_ms)
      || run.last_check_ms < 0 || run.last_check_ms > now)) return slots;
  eligible.sort((a, b) => a.last_check_ms - b.last_check_ms
    || (a.run_id < b.run_id ? -1 : a.run_id > b.run_id ? 1 : 0));
  const cycleMs = Math.ceil(eligible.length / capacity) * period;
  eligible.forEach((run, index) => {
    slots.set(run.run_id, { nextMs: first + Math.floor(index / capacity) * period, cycleMs });
  });
  return slots;
}

export function observationAge(stamp: number | undefined, now: number): string {
  if (!stamp || !Number.isSafeInteger(stamp) || stamp < 0) return "unknown";
  if (stamp > now) return "unknown · check clock";
  const seconds = Math.floor((now - stamp) / 1000);
  if (seconds < 60) return seconds + " s old";
  if (seconds < 3600) return Math.floor(seconds / 60) + " min old";
  if (seconds < 48 * 3600) return Math.floor(seconds / 3600) + " h old";
  return Math.floor(seconds / 86400) + " days old";
}

/** What the entry freeze means for a run's next entry check. */
export type EntryGate = "open" | "frozen" | "dropped" | "unknown";
type FreezeView = { state?: { generation: number | null; engaged: boolean }; stale: boolean } | null;

/**
 * Mirror the run engine: it refuses entries while frozen and drops a saved
 * decision whose freeze generation is not the current one, even after a release.
 */
export function entryGate(freeze: FreezeView, signal?: { freeze_generation?: number | null }): EntryGate {
  const state = freeze?.state;
  if (!freeze || !state || freeze.stale) return "unknown";
  if (state.engaged) return "frozen";
  if (state.generation === null) return "unknown";
  return signal && signal.freeze_generation !== state.generation ? "dropped" : "open";
}

/** A single check can ask for two books. The second must be later, never simultaneous. */
export function forecastWindow(
  now: number, expiry: number, next: number | null, retained?: number, maxAge = coverage.events.kalshi.max_age_ms,
  gate: EntryGate = "open",
): string {
  if (!Number.isSafeInteger(expiry)) return "Forecast expiry unknown.";
  if (now >= expiry) return "Forecast expired. No new entry.";
  if (gate === "frozen") return "Entries are frozen. Checks make no entry while the freeze lasts.";
  if (gate === "dropped") return "A freeze dropped the saved decision. The next check makes no entry.";
  if (next === null || next <= now) return "Time for a later book is unknown.";
  if (retained !== undefined && (!Number.isSafeInteger(retained) || retained <= 0 || retained > now)) {
    return "Retained signal age unknown.";
  }
  // A retained decision can use the first fresh observation in this check.
  const reusable = retained !== undefined && next <= retained + maxAge;
  const earliestBook = reusable ? next : next + 1;
  if (earliestBook >= expiry) return "The estimated hourly check is too late for a later book before forecast expiry.";
  if (retained !== undefined && !reusable) {
    return "The retained signal expires before this check. A new decision needs fresh quotes.";
  }
  return "A later book may arrive before forecast expiry if the contract is still open. Depth and timing can change.";
}
