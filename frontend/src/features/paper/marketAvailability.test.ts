import { describe, expect, it } from "vitest";
import { paperMarketAvailability } from "./marketAvailability";

describe("paper market availability", () => {
  it("identifies the BTC starters and existing SUI starter as scheduled", () => {
    expect(paperMarketAvailability("kraken", "XXBTZUSD", "1h")).toMatch(/scheduled public prices/i);
    expect(paperMarketAvailability("coinbase", "BTC-USD", "1h")).toMatch(/scheduled public prices/i);
    expect(paperMarketAvailability("kraken", "SUIUSD", "1h")).toMatch(/scheduled public prices/i);
    expect(paperMarketAvailability("kraken", "ETHUSD", "1h")).toMatch(/scheduled public prices/i);
    expect(paperMarketAvailability("coinbase", "ETH-USD", "1h")).toMatch(/scheduled public prices/i);
  });
  it.each([
    ["gate", "BTC-USDT"], ["okx", "BTC-USDT"], ["bybit", "BTCUSDT"], ["kucoin", "BTC-USDT"],
    ["bitget", "BTCUSDT"], ["htx", "BTCUSDT"], ["lbank", "BTC-USDT"], ["cryptocom", "BTC-USDT"],
    ["binanceus", "BTCUSD"], ["phemex", "BTCUSDT"], ["mexc", "BTCUSDT"],
    ["okx", "ETH-USDT"], ["okx", "SOL-USDT"], ["bybit", "ETHUSDT"], ["bybit", "SOLUSDT"],
    ["gate", "ETH-USDT"], ["gate", "SOL-USDT"], ["kucoin", "ETH-USDT"], ["kucoin", "SOL-USDT"],
    ["bingx", "BTC-USDT"], ["coinex", "BTCUSDT"], ["bitmart", "BTC-USDT"], ["weex", "BTCUSDT"],
  ])("offers each scheduled interval for %s %s", (venue, pair) => {
    for (const timeframe of ["1h", "4h", "1d"]) {
      expect(paperMarketAvailability(venue, pair, timeframe)).toMatch(/scheduled public prices/i);
    }
    expect(paperMarketAvailability(venue, pair, "5m")).toMatch(/not been verified/i);
  });
  it("distinguishes replay markets and unverified pairs", () => {
    expect(paperMarketAvailability("pionex", "BTC-USDT", "1h")).toMatch(/offline candle replay/i);
    expect(paperMarketAvailability("okx", "DOGE-USDT", "1h")).toMatch(/not been verified/i);
    expect(paperMarketAvailability("coinbase", "SUIUSD", "1h")).toMatch(/not been verified/i);
    expect(paperMarketAvailability("kraken", "XXBTZUSD", "5m")).toMatch(/not been verified/i);
    expect(paperMarketAvailability("kraken", "ETHUSD", "4h")).toMatch(/not been verified/i);
  });
});
