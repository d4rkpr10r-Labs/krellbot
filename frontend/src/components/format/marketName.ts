/**
 * A market's one name on screen (M41.15): the venue, then the pair,
 * "Kraken · BTC/USD". Every screen that names a market uses `formatMarket`,
 * so Kraken's BTC/USD never shows as "kraken XXBTZUSD" on one screen and
 * "Kraken · BTC/USD" on another.
 *
 * The name comes from the market's venue and pair only, so the same market
 * reads the same wherever it is shown:
 *
 * - The venue: how the venue writes its own name ("OKX", "Crypto.com"). A
 *   venue not listed here shows exactly as the engine sent it.
 * - The pair, in this order:
 *   1. Kraken's BTC/USD symbol, `XXBTZUSD`, which the app pins as the one
 *      stored spelling of that market (`src/markets/krakenBtcUsd.ts`; the
 *      engine's `native_pair` in `data/instruments.py`).
 *   2. A symbol that spells out its base and quote with "-" or "/"
 *      ("BTC-USD", "eth-usdt"), split there and upper-cased, as the engine's
 *      `human_pair` does.
 *   3. Anything else, a bare symbol such as `SUIUSD` or `BTCUSDT`, shows
 *      exactly as sent. Where a bare symbol ends its base and starts its
 *      quote is not something the screen guesses.
 *
 * Display only. These names never go into a request, a stored value, a
 * query, a test id or a storage key: those keep the exact venue and pair,
 * which a screen shows in a copyable Details row (`NameDetails`).
 */
import {
  KRAKEN_BTC_USD_DISPLAY,
  KRAKEN_BTC_USD_VENUE_SYMBOL,
} from "../../markets/krakenBtcUsd";

export type MarketName = { venue: string; pair: string };

/** How each venue Krellbot trades on paper writes its own name. */
const VENUE_NAMES: ReadonlyMap<string, string> = new Map([
  ["kraken", "Kraken"],
  ["coinbase", "Coinbase"],
  ["binance", "Binance"],
  ["gate", "Gate"],
  ["pionex", "Pionex"],
  ["okx", "OKX"],
  ["bybit", "Bybit"],
  ["kucoin", "KuCoin"],
  ["ourbit", "Ourbit"],
  ["toobit", "Toobit"],
  ["xt", "XT"],
  ["mexc", "MEXC"],
  ["deepcoin", "Deepcoin"],
  ["lbank", "LBank"],
  ["bitget", "Bitget"],
  ["htx", "HTX"],
  ["btcc", "BTCC"],
  ["cryptocom", "Crypto.com"],
  ["binanceus", "Binance.US"],
  ["phemex", "Phemex"],
  ["bingx", "BingX"],
  ["coinex", "CoinEx"],
  ["bitmart", "BitMart"],
  ["weex", "WEEX"],
]);

/** A base and a quote the symbol spells out, as the engine's `human_pair` reads them. */
const SPELLED_OUT = /^([A-Z0-9]{2,12})[/-]([A-Z0-9]{2,12})$/;

/** "Kraken" for `kraken`; a venue not listed here exactly as sent. */
export function formatVenueName(venue: string): string {
  return VENUE_NAMES.get(venue) ?? venue;
}

/** "BTC/USD", or null when the pair names no base and quote the screen can show without guessing. */
export function humanPair({ venue, pair }: MarketName): string | null {
  if (venue === "kraken" && pair === KRAKEN_BTC_USD_VENUE_SYMBOL) {
    return KRAKEN_BTC_USD_DISPLAY;
  }
  const spelled = SPELLED_OUT.exec(pair.trim().toUpperCase());
  return spelled === null ? null : `${spelled[1]}/${spelled[2]}`;
}

/** The pair's human name, or the symbol exactly as sent when it has none. */
export function formatPair(market: MarketName): string {
  return humanPair(market) ?? market.pair;
}

/** "Kraken · BTC/USD": the market's one name, or as much of it as is known. */
export function formatMarket(market: MarketName): string {
  return [formatVenueName(market.venue), formatPair(market)].filter((part) => part !== "").join(" · ");
}
