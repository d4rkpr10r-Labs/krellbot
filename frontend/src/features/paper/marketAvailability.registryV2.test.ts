/**
 * The registry v2 additions the workstation reads from its pinned copy:
 * two public venues with one pair each, two more Coinbase pairs, and
 * availability for all of them whether or not Strategies' opt-in is on.
 */
import { expect, it } from "vitest";
import expanded from "./expandedCoverage.json";
import coverage from "./paperCoverage.json";
import {
  EXTRA_VENUES,
  addedPaperPairs,
  paperMarketAvailability,
  paperPairOptions,
  publicCoverage,
  publicPair,
  publicVenue,
} from "./marketAvailability";

it("takes the public venues and their one pair from the pinned registry v2 copy", () => {
  expect([...EXTRA_VENUES].sort()).toEqual(Object.keys(expanded).filter((venue) => !Object.hasOwn(coverage.spot, venue)).sort());
  for (const venue of EXTRA_VENUES) {
    expect(Object.keys(expanded[venue].instruments)).toEqual([publicPair(venue)]);
    expect(publicCoverage(venue)).toBe(expanded[venue]);
    expect(publicVenue(venue)).toBe(true);
  }
  expect(publicVenue("kraken")).toBe(false);
  expect(publicVenue("toString")).toBe(false);
  expect(publicVenue(undefined)).toBe(false);
});

it("adds Coinbase's two pairs to the suggestions only on request, and reads them as scheduled either way", () => {
  expect(addedPaperPairs()).toEqual([{ venue: "coinbase", pairs: ["SOL-USD", "LINK-USD"] }]);
  expect(paperPairOptions("coinbase")).toEqual(["BTC-USD", "ETH-USD"]);
  expect(paperPairOptions("coinbase", 2)).toEqual(["BTC-USD", "ETH-USD", "SOL-USD", "LINK-USD"]);
  expect(paperPairOptions("toString", 2)).toEqual([]);
  for (const pair of ["SOL-USD", "LINK-USD"]) {
    for (const timeframe of ["1h", "4h", "1d"]) {
      expect(paperMarketAvailability("coinbase", pair, timeframe)).toMatch(/scheduled public prices/i);
    }
    expect(paperMarketAvailability("coinbase", pair, "5m")).toMatch(/not been verified/i);
  }
});
