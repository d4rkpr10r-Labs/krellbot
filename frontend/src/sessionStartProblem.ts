/**
 * Why a loopback session start failed, for the places that say so: the App
 * gate, the wizard's session message, and the shell's failure notices (Home
 * and Settings → This computer).
 *
 * A start and the reading of why it failed share one deadline, the same
 * 10 s as the existing session's CSRF read: the probe gets only what is left
 * of it, so no screen waits longer than that to say why.
 */
import {
  probeLoopbackSession,
  SESSION_START_DEADLINE_MS,
  type LoopbackSessionProbe,
} from "./loopbackSession";

/** What is left of the deadline of a start that began at `startedAt`. */
export function sessionStartBudgetLeft(startedAt: number): number {
  return startedAt + SESSION_START_DEADLINE_MS - Date.now();
}

/**
 * Why the start that began at `startedAt` failed, read within what is left
 * of its deadline. `null` when there is no answer to give (unclassified).
 */
export async function explainFailedSessionStart(
  startedAt: number,
): Promise<LoopbackSessionProbe | null> {
  try {
    return await probeLoopbackSession(sessionStartBudgetLeft(startedAt));
  } catch {
    return null;
  }
}

/**
 * `work`'s answer if it comes within `ms`, otherwise `late`. A late answer
 * is dropped here; the work itself is not cancelled.
 */
export function settleWithin<T>(work: Promise<T>, ms: number, late: T): Promise<T> {
  if (!(ms > 0)) {
    // An answer already in hand still counts; nothing more is waited for.
    return Promise.race([work, Promise.resolve(late)]);
  }
  let timer: ReturnType<typeof setTimeout> | null = null;
  const deadline = new Promise<T>((resolve) => {
    timer = setTimeout(() => {
      timer = null;
      resolve(late);
    }, ms);
  });
  return Promise.race([work, deadline]).finally(() => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  });
}
