import { describe, expect, it } from "vitest";
import { formatMarket, formatPair, formatVenueName, humanPair } from "./marketName";

describe("a venue's name on screen", () => {
  it("names the venues Krellbot knows the way the venue writes its own name", () => {
    expect(formatVenueName("kraken")).toBe("Kraken");
    expect(formatVenueName("coinbase")).toBe("Coinbase");
    expect(formatVenueName("okx")).toBe("OKX");
    expect(formatVenueName("kucoin")).toBe("KuCoin");
    expect(formatVenueName("cryptocom")).toBe("Crypto.com");
    expect(formatVenueName("binanceus")).toBe("Binance.US");
  });

  it("shows a venue it doesn't know exactly as the engine sent it, never a guessed name", () => {
    expect(formatVenueName("newvenue")).toBe("newvenue");
    expect(formatVenueName("")).toBe("");
  });
});

describe("a pair's human name", () => {
  it("names Kraken's BTC/USD symbol the way the app pins it", () => {
    expect(humanPair({ venue: "kraken", pair: "XXBTZUSD" })).toBe("BTC/USD");
    expect(formatPair({ venue: "kraken", pair: "XXBTZUSD" })).toBe("BTC/USD");
  });

  it("splits a symbol that spells out its base and quote, as the engine's human_pair does", () => {
    expect(humanPair({ venue: "coinbase", pair: "BTC-USD" })).toBe("BTC/USD");
    expect(humanPair({ venue: "okx", pair: "ETH-USDT" })).toBe("ETH/USDT");
    expect(humanPair({ venue: "kraken", pair: "BTC/USD" })).toBe("BTC/USD");
    expect(humanPair({ venue: "gate", pair: "sol-usdt" })).toBe("SOL/USDT");
  });

  it("has no human name for a bare symbol, so the symbol shows as it is rather than a guessed split", () => {
    expect(humanPair({ venue: "kraken", pair: "SUIUSD" })).toBeNull();
    expect(humanPair({ venue: "binance", pair: "BTCUSDT" })).toBeNull();
    expect(humanPair({ venue: "kraken", pair: "XBTUSD" })).toBeNull();
    expect(humanPair({ venue: "kraken", pair: "XETHZUSD" })).toBeNull();
    expect(humanPair({ venue: "cryptocom", pair: "BTC_USDT" })).toBeNull();
    expect(formatPair({ venue: "kraken", pair: "SUIUSD" })).toBe("SUIUSD");
    expect(formatPair({ venue: "binance", pair: "BTCUSDT" })).toBe("BTCUSDT");
  });

  it("names Kraken's symbol only on Kraken: the same letters elsewhere are another venue's symbol", () => {
    expect(humanPair({ venue: "binance", pair: "XXBTZUSD" })).toBeNull();
    expect(formatPair({ venue: "binance", pair: "XXBTZUSD" })).toBe("XXBTZUSD");
  });

  it("never names an empty or malformed pair", () => {
    expect(humanPair({ venue: "kraken", pair: "" })).toBeNull();
    expect(humanPair({ venue: "coinbase", pair: "BTC-" })).toBeNull();
    expect(humanPair({ venue: "coinbase", pair: "-USD" })).toBeNull();
    expect(humanPair({ venue: "coinbase", pair: "BTC-USD-PERP" })).toBeNull();
    expect(formatPair({ venue: "coinbase", pair: "BTC-USD-PERP" })).toBe("BTC-USD-PERP");
  });
});

describe("a market's one name", () => {
  it("is the venue, then the pair: the same text on every screen", () => {
    expect(formatMarket({ venue: "kraken", pair: "XXBTZUSD" })).toBe("Kraken · BTC/USD");
    expect(formatMarket({ venue: "coinbase", pair: "BTC-USD" })).toBe("Coinbase · BTC/USD");
    expect(formatMarket({ venue: "okx", pair: "BTC-USDT" })).toBe("OKX · BTC/USDT");
  });

  it("keeps a bare symbol and an unknown venue exactly as sent", () => {
    expect(formatMarket({ venue: "kraken", pair: "SUIUSD" })).toBe("Kraken · SUIUSD");
    expect(formatMarket({ venue: "newvenue", pair: "ABCXYZ" })).toBe("newvenue · ABCXYZ");
  });

  it("names what it has when the venue or the pair is missing", () => {
    expect(formatMarket({ venue: "kraken", pair: "" })).toBe("Kraken");
    expect(formatMarket({ venue: "", pair: "BTC-USD" })).toBe("BTC/USD");
    expect(formatMarket({ venue: "", pair: "" })).toBe("");
  });
});
