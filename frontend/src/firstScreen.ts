/**
 * The first screen of a browser that has not finished first-run setup.
 *
 * The App shows "Connecting…" until this answers, never the wizard: what
 * the wizard can offer depends on whether this browser has a session and on
 * what the home already holds.
 * - Session up: a wizard left mid-way resumes. Otherwise the home is read
 *   with the paper client's existing reads (armed runs, owned drafts). The
 *   first read to show a paper run or a saved strategy opens the workspace,
 *   since setup is behind this person, without waiting for the other; an
 *   empty home, or reads that fail or are still out at the deadline, open
 *   the wizard.
 * - Session down: a probe says why (`explainFailedSessionStart`). No
 *   session, or nothing answering, opens the failed-session notice. A retry
 *   that can work (an unused bootstrap token is on offer), or no answer at
 *   all (a page off loopback is never probed), opens the wizard, whose next
 *   action retries the session.
 * The start and the probe share the deadline of the start that began at
 * `startedAt` (10 s, the existing session's CSRF read). The home read gets
 * what is left of it, but never less than `HOME_READ_MIN_MS`, so a start
 * that answers just in time still gets a real read. "Connecting…" therefore
 * lasts at most 13 s. Nothing here sends a command or touches a token.
 */
import type { PaperArmedClient, PaperClient } from "./features/paper/client";
import { readFirstRunWizardState } from "./features/onboarding/firstRunWizardPersistence";
import type { LoopbackSessionProblem } from "./loopbackSession";
import {
  explainFailedSessionStart,
  sessionStartBudgetLeft,
  settleWithin,
} from "./sessionStartProblem";

export type FirstScreen =
  | { kind: "wizard" }
  | { kind: "workspace" }
  | { kind: "notice"; problem: LoopbackSessionProblem };

/** The reads that say whether a home already holds a paper run or a saved strategy. */
export type HomeReader = Pick<PaperArmedClient, "listArmed"> &
  Pick<PaperClient, "listOwnedDrafts">;

/**
 * The least time the home read gets, even when the session start used up
 * its deadline. With the start's 10 s, "Connecting…" lasts at most 13 s.
 */
export const HOME_READ_MIN_MS = 3000;

/**
 * True as soon as one read shows work; false once every read has answered
 * without any, or failed. A read that shows work wins over a slower one.
 */
function anyShowsWork(reads: ReadonlyArray<Promise<boolean>>): Promise<boolean> {
  return new Promise((resolve) => {
    let left = reads.length;
    if (left === 0) {
      resolve(false);
    }
    const done = () => {
      left -= 1;
      if (left === 0) {
        resolve(false);
      }
    };
    for (const read of reads) {
      read.then((holds) => (holds ? resolve(true) : done()), done);
    }
  });
}

/** Whether a read that answers within `budgetMs` shows a paper run or a saved strategy. */
async function homeHoldsWork(home: HomeReader, budgetMs: number): Promise<boolean> {
  const reads = [
    (async () => (await home.listArmed()).records.length > 0)(),
    (async () => ((await home.listOwnedDrafts?.()) ?? []).length > 0)(),
  ];
  // Reads still out at the deadline count as ones that showed nothing.
  return settleWithin(anyShowsWork(reads), budgetMs, false);
}

/** The first screen once this browser's session is up. */
export async function firstScreenWithSession(
  home: HomeReader,
  startedAt: number,
): Promise<FirstScreen> {
  try {
    const { status } = readFirstRunWizardState();
    if (status === "active") {
      // A wizard left mid-way resumes where it was.
      return { kind: "wizard" };
    }
    if (status === "skipped" || status === "completed") {
      return { kind: "workspace" };
    }
    const budget = Math.max(sessionStartBudgetLeft(startedAt), HOME_READ_MIN_MS);
    return (await homeHoldsWork(home, budget)) ? { kind: "workspace" } : { kind: "wizard" };
  } catch {
    return { kind: "wizard" };
  }
}

/** The first screen once the session start that began at `startedAt` settles. */
export async function firstScreenAfterStart(
  start: Promise<boolean>,
  startedAt: number,
  home: HomeReader,
): Promise<FirstScreen> {
  try {
    const up = await settleWithin(
      start.catch(() => false),
      sessionStartBudgetLeft(startedAt),
      false,
    );
    if (up) {
      return await firstScreenWithSession(home, startedAt);
    }
    const problem = await explainFailedSessionStart(startedAt);
    return problem === "no_session" || problem === "unreachable"
      ? { kind: "notice", problem }
      : { kind: "wizard" };
  } catch {
    return { kind: "wizard" };
  }
}
