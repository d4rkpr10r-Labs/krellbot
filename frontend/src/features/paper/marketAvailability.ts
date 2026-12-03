/** Known paper markets with scheduled candles or verified offline replay. */
const scheduledMarkets: Record<string, readonly string[]> = {
  kraken: ["XXBTZUSD", "SUIUSD", "ETHUSD"], coinbase: ["BTC-USD", "ETH-USD"], binance: ["BTCUSDT"],
  mexc: ["BTCUSDT"], gate: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], okx: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], bybit: ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
  kucoin: ["BTC-USDT", "ETH-USDT", "SOL-USDT"], lbank: ["BTC-USDT"], bitget: ["BTCUSDT"], htx: ["BTCUSDT"],
  cryptocom: ["BTC-USDT"], binanceus: ["BTCUSD"], phemex: ["BTCUSDT"],
  bingx: ["BTC-USDT"], coinex: ["BTCUSDT"], bitmart: ["BTC-USDT"], weex: ["BTCUSDT"],
};
const replayMarkets: Record<string, string> = {
  pionex: "BTC-USDT", ourbit: "BTCUSDT", toobit: "BTCUSDT", xt: "BTCUSDT",
  deepcoin: "BTC-USDT", btcc: "BTCUSDT",
};
export function paperPairOptions(venue: string): readonly string[] {
  return scheduledMarkets[venue] ?? (replayMarkets[venue] ? [replayMarkets[venue]] : []);
}

export function paperMarketAvailability(venue: string, pair: string, timeframe: string): string {
  if (scheduledMarkets[venue]?.includes(pair) &&
      ((pair === "ETHUSD" || pair === "ETH-USD") ? timeframe === "1h" : ["1h", "4h", "1d"].includes(timeframe))) {
    return "Scheduled public prices are available for this market.";
  }
  if (replayMarkets[venue] === pair) {
    return "This market needs an offline candle replay. Scheduled prices are not available yet.";
  }
  return "This market has not been verified for a scheduled paper run. Check the strategy market and available data.";
}
