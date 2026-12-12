/**
 * Which paper markets have scheduled public prices, which take an offline
 * candle replay, and which are not verified (M32.2).
 *
 * Whether a venue is a paper venue, and whether the scheduled tick fetches
 * its public candles, come from the engine's venue capability matrix once
 * the workstation has read it (`paper` and `public_data.scheduled`, see
 * `markets/qualifiedLiveVenues`). Before the read, and when it fails, this
 * build's own lists answer: the venues of `VERIFIED_PAIRS` and
 * `BUILD_SCHEDULED_VENUES`. tests/test_venue_capability_matrix.py pins them
 * to the engine's registries, so they say what this build's engine says. A
 * paper venue whose candles the tick does not fetch runs on an offline
 * candle replay.
 *
 * The matrix names venues, not pairs. The pack pair spellings verified for
 * paper runs on each venue stay here.
 */
import { venueCapabilityMatrixRead, type VenueMatrixRead } from "../../markets/qualifiedLiveVenues";

/** Pack pair spellings verified for paper runs, by venue. Every paper venue has one. */
const VERIFIED_PAIRS: Record<string, readonly string[]> = {
  kraken: ["XXBTZUSD", "SUIUSD", "ETHUSD"], coinbase: ["BTC-USD", "ETH-USD"], binance: ["BTCUSDT"],
  mexc: ["BTCUSDT"], gate: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], okx: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], bybit: ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
  kucoin: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], lbank: ["BTC-USDT"], bitget: ["BTCUSDT"], htx: ["BTCUSDT"],
  cryptocom: ["BTC-USDT"], binanceus: ["BTCUSD"], phemex: ["BTCUSDT"],
  bingx: ["BTC-USDT"], coinex: ["BTCUSDT"], bitmart: ["BTC-USDT"], weex: ["BTCUSDT"],
  pionex: ["BTC-USDT"], ourbit: ["BTCUSDT"], toobit: ["BTCUSDT"], xt: ["BTCUSDT"],
  deepcoin: ["BTC-USDT"], btcc: ["BTCUSDT"],
};

/** This build's engine: the venues its scheduled tick fetches public candles for, in its order. */
const BUILD_SCHEDULED_VENUES: readonly string[] = [
  "kraken", "coinbase", "binance", "mexc", "okx", "bybit", "gate", "kucoin", "bitget", "htx",
  "cryptocom", "lbank", "binanceus", "phemex", "bingx", "coinex", "bitmart", "weex",
];

/** Verified at one hour only; every other verified pair also at four hours and one day. */
const ONE_HOUR_PAIRS: readonly string[] = ["ETHUSD", "ETH-USD"];
const SCHEDULED_TIMEFRAMES: readonly string[] = ["1h", "4h", "1d"];

type PriceSource = "scheduled" | "replay";

/** How a paper run on `venue` gets its prices, or null when `venue` is not a paper venue. */
function priceSource(venue: string, read: VenueMatrixRead): PriceSource | null {
  if (read.state === "read") {
    const record = read.matrix.venues.find((candidate) => candidate.venue === venue);
    if (record === undefined || !record.paper) {
      return null;
    }
    return record.public_data.scheduled ? "scheduled" : "replay";
  }
  if (!Object.hasOwn(VERIFIED_PAIRS, venue)) {
    return null;
  }
  return BUILD_SCHEDULED_VENUES.includes(venue) ? "scheduled" : "replay";
}

function verifiedPairs(venue: string): readonly string[] {
  return Object.hasOwn(VERIFIED_PAIRS, venue) ? VERIFIED_PAIRS[venue] : [];
}

export function paperPairOptions(
  venue: string,
  read: VenueMatrixRead = venueCapabilityMatrixRead(),
): readonly string[] {
  return priceSource(venue, read) === null ? [] : verifiedPairs(venue);
}

export function paperMarketAvailability(
  venue: string,
  pair: string,
  timeframe: string,
  read: VenueMatrixRead = venueCapabilityMatrixRead(),
): string {
  const source = priceSource(venue, read);
  const verified = verifiedPairs(venue).includes(pair);
  const timeframes = ONE_HOUR_PAIRS.includes(pair) ? ["1h"] : SCHEDULED_TIMEFRAMES;
  if (source === "scheduled" && verified && timeframes.includes(timeframe)) {
    return "Scheduled public prices are available for this market.";
  }
  if (source === "replay" && verified) {
    return "This market needs an offline candle replay. Scheduled prices are not available yet.";
  }
  return "This market has not been verified for a scheduled paper run. Check the strategy market and available data.";
}
