/**
 * Which saved revision an armed run is using (M46.A1).
 *
 * Arming a saved revision (the first-run wizard, Run) marks it `deployed`.
 * The armed run itself carries the pack id, not the revision id, so the
 * running revision is the newest `deployed` revision whose pack id an armed
 * paper or live run carries. Nothing armed, or no such revision, is `null`:
 * Strategies then opens today's empty draft.
 */
import type { FleetArmedClient, FleetArmedView } from "../paper/client";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes } from "./libraryClient";

export type ArmedMode = "paper" | "live";

export type ArmedRevision = {
  revision: OwnedRevisionBytes;
  mode: ArmedMode;
  venue: string;
  pair: string;
};

export type ArmedMatch = {
  summary: OwnedDraftSummary;
  mode: ArmedMode;
  venue: string;
  pair: string;
};

function armedMode(mode: string): ArmedMode | null {
  return mode === "paper" || mode === "live" ? mode : null;
}

/** The newest deployed revision an armed paper or live run carries, or null. */
export function pickArmedRevision(
  fleet: FleetArmedView,
  owned: ReadonlyArray<OwnedDraftSummary>,
): ArmedMatch | null {
  const deployed = owned
    .filter((summary) => summary.state === "deployed" && summary.id !== "")
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  for (const summary of deployed) {
    for (const run of fleet.deployments) {
      const mode = armedMode(run.mode);
      if (mode !== null && run.pack_id === summary.id) {
        return { summary, mode, venue: run.venue, pair: run.pair };
      }
    }
  }
  return null;
}

/** Read the armed runs and the library, then the running revision's bytes. */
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
  const revision = await library.getJson(match.summary.revision_id);
  return { revision, mode: match.mode, venue: match.venue, pair: match.pair };
}
