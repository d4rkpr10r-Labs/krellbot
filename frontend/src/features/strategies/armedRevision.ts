/**
 * Which saved revision an armed run is using (M46.A1).
 *
 * Arming a saved revision (the first-run wizard, Run) marks it `deployed`,
 * and it stays `deployed` after something else is armed. The armed run
 * carries the pack id, not the revision id. So a revision is the running one
 * only when it is the single `deployed` revision with that pack id. When
 * several are, the run does not say which it uses, and none is shown as
 * running. Nothing armed, or no such revision, is `null`: Strategies then
 * opens today's empty draft.
 */
import type { FleetArmedClient, FleetArmedView } from "../paper/client";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes } from "./libraryClient";

export type ArmedMode = "paper" | "live";

export type ArmedRevision = {
  mode: ArmedMode;
  venue: string;
  pair: string;
  /** The armed run's pack id. */
  packId: string;
  /** The strategy's label, from its newest armed revision; the pack id when it has none. */
  label: string;
  /**
   * The running revision's bytes, when it is the only saved revision of this
   * strategy that was armed. `null` when several were: the run does not say
   * which one it uses.
   */
  revision: OwnedRevisionBytes | null;
  /** The saved revisions of this strategy that were armed, newest first. */
  candidates: string[];
};

export type ArmedMatch = {
  /** Deployed revisions with the run's pack id, newest first. */
  candidates: OwnedDraftSummary[];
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

/**
 * The armed paper or live run with saved revisions in the library, and those
 * revisions. With several such runs, the one whose newest revision is newest.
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
    const candidates = owned
      .filter((summary) => summary.state === "deployed" && summary.id === run.pack_id)
      .sort(newestFirst);
    if (candidates.length === 0) {
      continue;
    }
    if (best === null || candidates[0].created_at > best.candidates[0].created_at) {
      best = { candidates, mode, venue: run.venue, pair: run.pair, packId: run.pack_id };
    }
  }
  return best;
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
  const only = match.candidates.length === 1 ? match.candidates[0] : null;
  const revision = only === null ? null : await library.getJson(only.revision_id);
  const label = match.candidates.find((summary) => summary.label.trim() !== "")?.label ?? match.packId;
  return {
    mode: match.mode,
    venue: match.venue,
    pair: match.pair,
    packId: match.packId,
    label,
    revision,
    candidates: match.candidates.map((summary) => summary.revision_id),
  };
}
