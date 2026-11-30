/**
 * The Scheduler deep link (M39.38). Contract: KRELL-SIGNAL-20261010.
 *
 * `/?view=operations&focus=scheduler` opens Operations with the Scheduler
 * section open and keyboard focus on its install control. Run, Guided and
 * the first-run wizard use it for "Turn on the hourly check", and paper
 * health's "Review automatic checks" uses it when the hourly check is the
 * cause. Operations drops `focus` from the address once it has landed, so a
 * reload or another view doesn't repeat it.
 */

export const OPERATIONS_FOCUS_QUERY = "focus";
export const SCHEDULER_FOCUS = "scheduler";

/** Operations → Scheduler, with focus on its install control. */
export const SCHEDULER_SETUP_HREF = `/?view=operations&${OPERATIONS_FOCUS_QUERY}=${SCHEDULER_FOCUS}`;

/** True when a location's search asks Operations to focus the Scheduler. */
export function schedulerFocusRequested(search: string): boolean {
  const raw = search.startsWith("?") ? search.slice(1) : search;
  return new URLSearchParams(raw).get(OPERATIONS_FOCUS_QUERY) === SCHEDULER_FOCUS;
}

/** Drop `focus` from the current address, keeping every other param and the hash. */
export function clearSchedulerFocus(): void {
  if (typeof window === "undefined") {
    return;
  }
  const url = new URL(window.location.href);
  if (!url.searchParams.has(OPERATIONS_FOCUS_QUERY)) {
    return;
  }
  url.searchParams.delete(OPERATIONS_FOCUS_QUERY);
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}
