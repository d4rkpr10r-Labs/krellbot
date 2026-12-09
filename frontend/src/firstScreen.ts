/**
 * The first screen of a browser that has not finished first-run setup.
 *
 * The App shows "Connecting…" until this answers, never the wizard: what
 * the wizard can offer depends on whether this browser has a session and on
 * what the home already holds.
 * - Session up: a wizard left mid-way resumes. Otherwise the home is read
 *   with the paper client's existing reads (armed runs, owned drafts). A
 *   paper run or a saved strategy means setup is behind this person, so the
 *   workspace opens; an empty home, or a read that fails, opens the wizard.
 * - Session down: a probe says why (`explainFailedSessionStart`). No
 *   session, or nothing answering, opens the failed-session notice. A retry
 *   that can work (an unused bootstrap token is on offer), or no answer at
 *   all, opens the wizard, whose next action retries the session.
 * All of it fits in the deadline of the start that began at `startedAt`
 * (10 s, the existing session's CSRF read), so "Connecting…" never lasts
 * longer. Nothing here sends a command or touches a token.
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

/** Whether a read that answers within `budgetMs` shows a paper run or a saved strategy. */
async function homeHoldsWork(home: HomeReader, budgetMs: number): Promise<boolean> {
  if (!(budgetMs > 0)) {
    return false;
  }
  const reads: Promise<ReadonlyArray<PromiseSettledResult<boolean>>> = Promise.allSettled([
    (async () => (await home.listArmed()).records.length > 0)(),
    (async () => ((await home.listOwnedDrafts?.()) ?? []).length > 0)(),
  ]);
  // A read still out at the deadline counts as one that failed.
  const settled = await settleWithin(reads, budgetMs, []);
  return settled.some((read) => read.status === "fulfilled" && read.value);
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
    return (await homeHoldsWork(home, sessionStartBudgetLeft(startedAt)))
      ? { kind: "workspace" }
      : { kind: "wizard" };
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
