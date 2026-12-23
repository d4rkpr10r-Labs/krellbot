/**
 * An armed run's strategy by the name Run gives it (M41.15), for screens
 * whose run rows carry only the strategy's id: Home's paper run line and
 * Operations' deployment rows (`/api/v1/operations` sends `pack_id`, no
 * label). Without this, a drafted `my-trend` saved as "Trend follow" read
 * "my-trend" there and "Trend follow" on Run and Strategies, and a starter
 * saved under the person's own name read as the starter.
 *
 * The labels come from the saved strategies read Guided Run already makes
 * (`GET /api/v1/strategies/drafts`, `PaperClient.listOwnedDrafts`), and a
 * run's label is picked exactly the way Guided Run's watch facts and runs
 * list pick it: the newest runnable revision of the strategy whose id is the
 * run's, trading the run's market (`runnableStrategies`,
 * `engineStrategyLabel`). The name is then `formatStrategyName`'s.
 *
 * The read is made once, and again whenever the set of armed strategy ids
 * changes, so a strategy armed since the last read is named too. A re-read
 * keeps the last answer on screen until the next one lands, and a failed
 * re-read keeps it. Until a first read answers, when it fails, or when the
 * screen has no reader, a run is named by its id alone, as before this read
 * existed: a shipped starter by its title, anything else by its slug. Nothing
 * here invents a name.
 *
 * Display only: the name never goes into a request, a stored value, a query,
 * a test id or a storage key.
 */
import { useEffect, useMemo, useState } from "react";
import type { PaperArmDraftSummary } from "../../features/paper/client";
import { runnableStrategies } from "../../features/run-guided/guidedSteps";
import { engineStrategyLabel } from "../../features/run-guided/watchFacts";
import { formatStrategyName } from "./strategyName";

/** What a run row carries that names its strategy and market. */
export type ArmedRunIdentity = { pack_id: string; venue: string; pair: string };

/** A screen's reader of the saved strategies (`PaperClient.listOwnedDrafts`). */
export type SavedStrategiesReader = { listOwnedDrafts?(): Promise<PaperArmDraftSummary[]> };

/** The run's one name: its saved label when the read names it, else its id alone. */
export function savedStrategyName(
  strategies: readonly PaperArmDraftSummary[] | null,
  run: ArmedRunIdentity,
): string {
  if (strategies === null) {
    return formatStrategyName(run.pack_id);
  }
  return formatStrategyName(run.pack_id, engineStrategyLabel(strategies, run.pack_id, run));
}

/**
 * The saved strategies that name `runs`, read through `reader`; null until a
 * first read answers, when it fails, or with no reader. Re-read when the set
 * of the runs' strategy ids changes.
 */
export function useSavedStrategies(
  reader: SavedStrategiesReader | undefined,
  runs: readonly ArmedRunIdentity[],
): readonly PaperArmDraftSummary[] | null {
  const [strategies, setStrategies] = useState<readonly PaperArmDraftSummary[] | null>(null);
  // One key per set of strategy ids, in any order, so a new read follows a
  // new strategy, not every poll that returns the same runs.
  const idsKey = useMemo(
    () => Array.from(new Set(runs.map((run) => run.pack_id))).sort().join("\n"),
    [runs],
  );
  const hasRuns = runs.length > 0;
  useEffect(() => {
    const list = reader?.listOwnedDrafts;
    if (!hasRuns || typeof list !== "function") {
      return;
    }
    let cancelled = false;
    let pending: Promise<PaperArmDraftSummary[]>;
    try {
      pending = Promise.resolve(list.call(reader));
    } catch {
      return;
    }
    pending.then(
      (rows) => {
        if (!cancelled && Array.isArray(rows)) setStrategies(runnableStrategies(rows));
      },
      () => {
        // A failed read names nothing new: the last answer, or the ids alone, stay.
      },
    );
    return () => {
      cancelled = true;
    };
  }, [reader, idsKey, hasRuns]);
  return strategies;
}
