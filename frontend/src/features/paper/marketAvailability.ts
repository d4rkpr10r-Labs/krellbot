import expanded from "./expandedCoverage.json" with { type: "json" };
import coverage from "./paperCoverage.json" with { type: "json" };

// This offline copy is pinned to application.venue_capabilities.coverage()
// by test_paper_capabilities. It contains no scheduler state or last checks.
export type SpotCoverage = Omit<(typeof coverage.spot)[keyof typeof coverage.spot], "fee_bps" | "instruments"> & {
  fee_bps: number | null;
  instruments: Record<string, readonly string[]>;
};

const venues: Record<string, SpotCoverage> = { ...coverage.spot, ...expanded };

export const EXTRA_VENUES = ["hyperliquid", "hollaex"] as const;
export type PublicVenue = typeof EXTRA_VENUES[number];
export function publicVenue(venue: unknown): venue is PublicVenue {
  return venue === "hyperliquid" || venue === "hollaex";
}
export function publicPair(venue: PublicVenue): string {
  return Object.keys(expanded[venue].instruments)[0];
}

function venueCoverage(venue: string): SpotCoverage | undefined {
  return Object.hasOwn(venues, venue) ? venues[venue] : undefined;
}

export function paperPairOptions(venue: string, version: 1 | 2 = 1): readonly string[] {
  if (version === 1) {
    const original: Record<string, SpotCoverage> = coverage.spot;
    return Object.hasOwn(original, venue) ? Object.keys(original[venue].instruments) : [];
  }
  return Object.keys(venueCoverage(venue)?.instruments ?? {});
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
