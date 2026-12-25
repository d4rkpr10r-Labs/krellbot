import expanded from "./expandedCoverage.json" with { type: "json" };
import coverage from "./paperCoverage.json" with { type: "json" };

// These offline copies are pinned to application.venue_capabilities.coverage():
// paperCoverage.json to registry 1 by test_paper_capabilities, and
// expandedCoverage.json to exactly the rows registry 2 adds or changes by
// test_expanded_picker. They contain no scheduler state or last checks.
// Explicit JSON import attributes keep this module loadable from plain
// Node ESM, which the strategy builder's Python tests use.
export type SpotCoverage = Omit<(typeof coverage.spot)[keyof typeof coverage.spot], "fee_bps" | "instruments"> & {
  /** A whole bps rate, or null when the run reads the rate from the venue's public terms (HollaEx's hosted tier one). */
  fee_bps: number | null;
  instruments: Record<string, readonly string[]>;
};

const original: Record<string, SpotCoverage> = coverage.spot;
const extended: Record<string, SpotCoverage> = expanded;
// An existing draft, arm or holding on an additional market reads the same
// coverage whether or not Strategies' opt-in is on.
const venues: Record<string, SpotCoverage> = { ...original, ...extended };

/** The registry v2 public paper venues, each with exactly one pair. */
export const EXTRA_VENUES = ["hyperliquid", "hollaex"] as const;
export type PublicVenue = (typeof EXTRA_VENUES)[number];

export function publicVenue(venue: unknown): venue is PublicVenue {
  return typeof venue === "string" && (EXTRA_VENUES as readonly string[]).includes(venue);
}

/** The one pair registry v2 admits on a public venue. */
export function publicPair(venue: PublicVenue): string {
  return Object.keys(expanded[venue].instruments)[0];
}

/** A public venue's coverage: its source, schedule, paper fee and slippage. */
export function publicCoverage(venue: PublicVenue): SpotCoverage {
  return extended[venue];
}

function venueCoverage(venue: string): SpotCoverage | undefined {
  return Object.hasOwn(venues, venue) ? venues[venue] : undefined;
}

/** Pair suggestions: the original registry's (1), or with registry v2's additions (2). */
export function paperPairOptions(venue: string, version: 1 | 2 = 1): readonly string[] {
  const rows = version === 1 ? original : venues;
  return Object.hasOwn(rows, venue) ? Object.keys(rows[venue].instruments) : [];
}

/** Registry v2's extra pair suggestions on original venues (Coinbase SOL-USD and LINK-USD). */
export function addedPaperPairs(): Array<{ venue: string; pairs: string[] }> {
  return Object.keys(extended)
    .filter((venue) => !publicVenue(venue))
    .map((venue) => ({
      venue,
      pairs: paperPairOptions(venue, 2).filter((pair) => !paperPairOptions(venue).includes(pair)),
    }));
}

export function paperCoverage(venue: string, pair: string, timeframe: string): SpotCoverage | null {
  const spec = venueCoverage(venue);
  if (!spec || !Object.hasOwn(spec.instruments, pair)) return null;
  return spec.instruments[pair].includes(timeframe) ? spec : null;
}

export function paperMarketAvailability(venue: string, pair: string, timeframe: string): string {
  const spec = paperCoverage(venue, pair, timeframe);
  if (!spec) return "This market has not been verified for a scheduled paper run. Check the strategy market and available data.";
  return spec.file_only
    ? "This market needs an offline candle replay. Scheduled prices are not available yet."
    : "Scheduled public prices are available for this market.";
}
