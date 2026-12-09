/**
 * A market's one name on screen (M41.15): the venue, then the pair,
 * "Kraken · BTC/USD". Every screen that names a market uses `formatMarket`,
 * and the Operations journal splits a pair with the same rule (`plainPair`),
 * so Kraken's BTC/USD never shows as "kraken XXBTZUSD" on one screen and
 * "Kraken · BTC/USD" on another, and "SUIUSD" never reads "SUIUSD" on Run
 * and "SUI/USD on Kraken" in the journal.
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
 *   2. Base and quote, split the way the paper engine splits a pair for its
 *      own accounting (`base_quote` in `application/paper.py`): at a "-"
 *      (or a "/" or "_"); else before a USDT, USDC or USD at the end; else,
 *      for six characters or more, before the last three. A base of XBT
 *      reads BTC. "SUIUSD" → "SUI/USD", "BTCUSDT" → "BTC/USDT",
 *      "ETH-USD" → "ETH/USD". Letters keep the case they were sent in.
 *   3. Anything else, a symbol too short to split ("ABCD") or not a plain
 *      symbol at all ("BTC-USD-PERP"), shows exactly as sent.
 *
 * The split guesses no other Kraken prefix: like the engine's, it reads
 * "XETHZUSD" as "XETHZ/USD".
 *
 * Display only. These names never go into a request, a stored value, a
 * query, a test id or a storage key: those keep the exact venue and pair,
 * and a screen shows the venue symbol in a copyable Details row
 * (`NameDetails`).
 */
import {
  KRAKEN_BTC_USD_DISPLAY,
  KRAKEN_BTC_USD_VENUE_SYMBOL,
} from "../../markets/krakenBtcUsd";

export type MarketName = { venue: string; pair: string };

/** How each venue Krellbot trades on paper, or reads prices from, writes its own name. */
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
  ["hollaex", "HollaEx"],
  ["hyperliquid", "Hyperliquid"],
]);

/** A plain symbol: letters and digits, with at most one "-", "/" or "_" between a base and a quote. */
const PAIR_SHAPE = /^[A-Za-z0-9]{2,24}(?:[-/_][A-Za-z0-9]{2,12})?$/;
const SEPARATED = /^([A-Za-z0-9]+)[-/_]([A-Za-z0-9]+)$/;
/** The quotes the engine strips from the end of a compact symbol, longest first. */
const QUOTE_SUFFIXES = ["USDT", "USDC", "USD"] as const;

/** "Kraken" for `kraken`; a venue not listed here exactly as sent. */
export function formatVenueName(venue: string): string {
  return VENUE_NAMES.get(venue) ?? venue;
}

/** Base and quote as the engine's `base_quote` reads a plain symbol, or null when it names none. */
function baseQuote(pair: string): [string, string] | null {
  if (!PAIR_SHAPE.test(pair)) {
    return null;
  }
  const separated = SEPARATED.exec(pair);
  if (separated !== null) {
    return [separated[1], separated[2]];
  }
  const quote = QUOTE_SUFFIXES.find((suffix) => pair.endsWith(suffix) && pair.length > suffix.length);
  if (quote !== undefined) {
    return [pair.slice(0, -quote.length), quote];
  }
  return pair.length >= 6 ? [pair.slice(0, -3), pair.slice(-3)] : null;
}

function joined([base, quote]: [string, string]): string {
  return `${base === "XBT" ? "BTC" : base}/${quote}`;
}

/**
 * A pair as base/quote, with no venue: "SOLUSD" → "SOL/USD", "XBTUSD" →
 * "BTC/USD". A plain symbol too short to split comes back as it is; anything
 * that is not a plain symbol comes back as "", so a line built from a record
 * never echoes it.
 */
export function plainPair(pair: string): string {
  if (!PAIR_SHAPE.test(pair)) {
    return "";
  }
  const split = baseQuote(pair);
  return split === null ? pair : joined(split);
}

/** "BTC/USD", or null when the pair names no base and quote. */
export function humanPair({ venue, pair }: MarketName): string | null {
  if (venue === "kraken" && pair === KRAKEN_BTC_USD_VENUE_SYMBOL) {
    return KRAKEN_BTC_USD_DISPLAY;
  }
  const split = baseQuote(pair);
  return split === null ? null : joined(split);
}

/** The pair's human name, or the symbol exactly as sent when it has none. */
export function formatPair(market: MarketName): string {
  return humanPair(market) ?? market.pair;
}

/** "Kraken · BTC/USD": the market's one name, or as much of it as is known. */
export function formatMarket(market: MarketName): string {
  return [formatVenueName(market.venue), formatPair(market)].filter((part) => part !== "").join(" · ");
}
