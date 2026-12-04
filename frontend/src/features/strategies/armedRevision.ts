/**
 * Which saved revision an armed run is using (M46.A1).
 *
 * Each armed run's fleet row carries `revision_id`: the saved library revision
 * whose exact bytes the run armed and still reads, or `null` when that can't
 * be verified (a different file armed by path, or an armed file that is
 * missing, unreadable or changed since). Only that id names a revision as
 * running. A revision that is merely `deployed` with the run's pack id may be
 * an older arm, so it is never shown as running.
 *
 * - A run whose `revision_id` is in the library: that revision, read-only.
 * - A run whose revision can't be verified, while saved revisions of its
 *   strategy were armed before: the run, with no revision named.
 * - Nothing armed, or no armed run the library knows: `null`, and Strategies
 *   opens today's empty draft.
 */
import type { FleetArmedClient, FleetArmedDeployment, FleetArmedView } from "../paper/client";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes } from "./libraryClient";

export type ArmedMode = "paper" | "live";

export type ArmedRevision = {
  mode: ArmedMode;
  venue: string;
  pair: string;
  /** The armed run's pack id. */
  packId: string;
  /** The strategy's label, from the running revision or its newest earlier arm; the pack id when it has none. */
  label: string;
  /** The running revision's bytes. `null` when the run's revision can't be verified. */
  revision: OwnedRevisionBytes | null;
  /**
   * Saved revisions of this strategy that were armed before, newest first.
   * Listed only when `revision` is `null`, without naming any as running.
   */
  previouslyArmed: string[];
};

export type ArmedMatch = {
  /** The library revision the run uses, by the fleet row's exact `revision_id`. */
  running: OwnedDraftSummary | null;
  /** When `running` is `null`: deployed revisions with the run's pack id, newest first. */
  previouslyArmed: OwnedDraftSummary[];
  mode: ArmedMode;
  venue: string;
  pair: string;
  packId: string;
};

function armedMode(mode: string): ArmedMode | null {
  return mode === "paper" || mode === "live" ? mode : null;
}

function newestFirst(a: OwnedDraftSummary, b: OwnedDraftSummary): number {
  return a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0;
}

function runningRevision(
  run: FleetArmedDeployment,
  owned: ReadonlyArray<OwnedDraftSummary>,
): OwnedDraftSummary | null {
  const revisionId = run.revision_id;
  if (typeof revisionId !== "string" || revisionId === "") {
    return null;
  }
  return owned.find((summary) => summary.revision_id === revisionId) ?? null;
}

function newestOf(match: ArmedMatch): string {
  return (match.running ?? match.previouslyArmed[0]).created_at;
}

/** A run with a known revision comes before one without; then the newer revision. */
function outranks(a: ArmedMatch, b: ArmedMatch): boolean {
  if ((a.running === null) !== (b.running === null)) {
    return a.running !== null;
  }
  return newestOf(a) > newestOf(b);
}

/**
 * The armed paper or live run the library knows, and the revision it uses.
 * With several such runs, one whose revision is known, then the newest.
 */
export function pickArmedRevision(
  fleet: FleetArmedView,
  owned: ReadonlyArray<OwnedDraftSummary>,
): ArmedMatch | null {
  let best: ArmedMatch | null = null;
  for (const run of fleet.deployments) {
    const mode = armedMode(run.mode);
    if (mode === null || run.pack_id === "") {
      continue;
    }
    const running = runningRevision(run, owned);
    const previouslyArmed =
      running !== null
        ? []
        : owned
            .filter((summary) => summary.state === "deployed" && summary.id === run.pack_id)
            .sort(newestFirst);
    if (running === null && previouslyArmed.length === 0) {
      continue;
    }
    const match: ArmedMatch = { running, previouslyArmed, mode, venue: run.venue, pair: run.pair, packId: run.pack_id };
    if (best === null || outranks(match, best)) {
      best = match;
    }
  }
  return best;
}

function firstLabel(summaries: ReadonlyArray<OwnedDraftSummary>): string | null {
  return summaries.find((summary) => summary.label.trim() !== "")?.label ?? null;
}

/** Read the armed runs and the library, then the running revision's bytes when it is known. */
export async function loadArmedRevision(
  armedRuns: FleetArmedClient,
  library: LibraryClient,
): Promise<ArmedRevision | null> {
  const [fleet, owned] = await Promise.all([armedRuns.listFleet(), library.listOwned()]);
  if (fleet.deployments.length === 0) {
    return null;
  }
  const match = pickArmedRevision(fleet, owned);
  if (match === null) {
    return null;
  }
  const revision = match.running === null ? null : await library.getJson(match.running.revision_id);
  const label =
    firstLabel(match.running === null ? match.previouslyArmed : [match.running]) ?? match.packId;
  return {
    mode: match.mode,
    venue: match.venue,
    pair: match.pair,
    packId: match.packId,
    label,
    revision,
    previouslyArmed: match.previouslyArmed.map((summary) => summary.revision_id),
  };
}
