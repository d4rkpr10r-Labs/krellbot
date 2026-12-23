import { expect, it } from "vitest";
import { paperMarketAvailability, paperPairOptions } from "./marketAvailability";
import coverage from "./paperCoverage.json";

it("resolves every verified venue, pair and interval from the pinned matrix", () => {
  for (const [venue, spec] of Object.entries(coverage.spot)) {
    expect(paperPairOptions(venue)).toEqual(Object.keys(spec.instruments));
    for (const [pair, periods] of Object.entries(spec.instruments)) {
      for (const timeframe of periods) {
        expect(paperMarketAvailability(venue, pair, timeframe))
          .toMatch(spec.file_only ? /offline candle replay/i : /scheduled public prices/i);
      }
      expect(paperMarketAvailability(venue, pair, "5m")).toMatch(/not been verified/i);
    }
  }
  expect(paperPairOptions("toString")).toEqual([]);
  expect(paperMarketAvailability("kraken", "__proto__", "1h")).toMatch(/not been verified/i);
});
