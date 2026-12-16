/**
 * A venue's name on screen, from the engine's venue capability matrix (M46.H1).
 *
 * The engine names every venue it knows in its matrix: each record's
 * `display_name`, read from its one registry
 * (`krellbot.application.venue_display_names`). A screen that names a venue
 * asks `venueDisplayName` (or `venueNameOrId`) instead of keeping a map of its
 * own, and a screen that names a market asks `marketDisplayName` instead of
 * `formatMarket`. `venueDisplayName` answers from the workstation's current
 * read of the matrix (`markets/qualifiedLiveVenues`):
 *
 * - Read, and the matrix lists the venue with a name: the engine's name.
 * - Read, and the matrix lists the venue with no name (an engine older than
 *   `display_name` serves none; an engine with no name for the venue serves
 *   null): this build's name for it, else null.
 * - Read, and the matrix does not list the venue: null. The engine does not
 *   know it, so no name is claimed for it.
 * - Not read yet, or the read failed: this build's name for it, else null.
 *
 * This build's names are its one copy, `formatVenueName` in
 * `components/format/marketName.ts`, which
 * tests/test_venue_matrix_names_every_venue.py pins to the engine's registry:
 * until the matrix is read, screens answer from the build's own venue lists,
 * as App.tsx says, and those say what this build's engine says.
 *
 * Null means no name is known. `venueNameOrId` then shows the venue id
 * exactly as sent, as the screens always showed a venue they did not know;
 * Krell's confirm questions leave the venue out instead, so model text never
 * reaches them. It never throws, whatever the venue id.
 *
 * Display only: a name never goes into a request, a stored value, a query, a
 * test id or a storage key; those keep the venue id.
 *
 * A component that shows a venue name calls `useVenueMatrixRead()` in its
 * own body, so it renders again when the read arrives, fails or is
 * forgotten.
 */
import { useSyncExternalStore } from "react";
import { formatPair, formatVenueName, type MarketName } from "../components/format/marketName";
import {
  subscribeVenueCapabilityMatrix,
  venueCapabilityMatrixRead,
  type VenueMatrixRead,
} from "../markets/qualifiedLiveVenues";

export type { VenueMatrixRead };

/** This build's name for `venue`, or null when its copy names none. */
function buildName(venue: string): string | null {
  // `formatVenueName` returns a venue its copy does not name exactly as sent.
  const name = formatVenueName(venue);
  return name === venue ? null : name;
}

/** The venue's name, or null when none is known (see above). */
export function venueDisplayName(venue: string, read: VenueMatrixRead = venueCapabilityMatrixRead()): string | null {
  if (read.state !== "read") {
    return buildName(venue);
  }
  const record = read.matrix.venues.find((candidate) => candidate.venue === venue);
  if (record === undefined) {
    return null;
  }
  return record.display_name ?? buildName(venue);
}

/** The venue's name, or the venue id exactly as sent when no name is known. */
export function venueNameOrId(venue: string, read: VenueMatrixRead = venueCapabilityMatrixRead()): string {
  return venueDisplayName(venue, read) ?? venue;
}

/**
 * "Kraken · BTC/USD": the market's one name (M41.15), its venue named as
 * `venueNameOrId` names it and its pair as `formatPair` does. Until the
 * matrix is read, and when the read fails, it is exactly `formatMarket`'s.
 */
export function marketDisplayName(market: MarketName, read: VenueMatrixRead = venueCapabilityMatrixRead()): string {
  return [venueNameOrId(market.venue, read), formatPair(market)].filter((part) => part !== "").join(" · ");
}

/** The workstation's current read of the matrix; the caller renders again whenever it changes. */
export function useVenueMatrixRead(): VenueMatrixRead {
  return useSyncExternalStore(subscribeVenueCapabilityMatrix, venueCapabilityMatrixRead, venueCapabilityMatrixRead);
}
