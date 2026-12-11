import { describe, expect, it } from "vitest";
import { formatMarket, formatPair, formatVenueName, humanPair, plainPair } from "./marketName";

describe("a venue's name on screen", () => {
  it("names the venues Krellbot knows the way the venue writes its own name", () => {
    expect(formatVenueName("kraken")).toBe("Kraken");
    expect(formatVenueName("coinbase")).toBe("Coinbase");
    expect(formatVenueName("okx")).toBe("OKX");
    expect(formatVenueName("kucoin")).toBe("KuCoin");
    expect(formatVenueName("cryptocom")).toBe("Crypto.com");
    expect(formatVenueName("binanceus")).toBe("Binance.US");
    expect(formatVenueName("hollaex")).toBe("HollaEx");
    expect(formatVenueName("hyperliquid")).toBe("Hyperliquid");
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

  it("splits a symbol that spells out its base and quote at the separator, keeping its letters as sent", () => {
    expect(humanPair({ venue: "coinbase", pair: "BTC-USD" })).toBe("BTC/USD");
    expect(humanPair({ venue: "okx", pair: "ETH-USDT" })).toBe("ETH/USDT");
    expect(humanPair({ venue: "kraken", pair: "BTC/USD" })).toBe("BTC/USD");
    expect(humanPair({ venue: "cryptocom", pair: "BTC_USDT" })).toBe("BTC/USDT");
    expect(humanPair({ venue: "gate", pair: "sol-usdt" })).toBe("sol/usdt");
  });

  it("splits a bare symbol the way the paper engine splits it for its accounting", () => {
    // `base_quote` in application/paper.py: a USDT, USDC or USD quote first, then the last three.
    expect(humanPair({ venue: "kraken", pair: "SUIUSD" })).toBe("SUI/USD");
    expect(humanPair({ venue: "binance", pair: "BTCUSDT" })).toBe("BTC/USDT");
    expect(humanPair({ venue: "binance", pair: "ETHUSDC" })).toBe("ETH/USDC");
    expect(humanPair({ venue: "binance", pair: "ETHBTC" })).toBe("ETH/BTC");
    expect(humanPair({ venue: "kraken", pair: "XBTUSD" })).toBe("BTC/USD");
    expect(formatPair({ venue: "kraken", pair: "SUIUSD" })).toBe("SUI/USD");
  });

  it("guesses no Kraken prefix but XXBTZUSD's: other X…Z… symbols read as the engine's split reads them", () => {
    expect(humanPair({ venue: "kraken", pair: "XETHZUSD" })).toBe("XETHZ/USD");
  });

  it("names Kraken's BTC/USD symbol so only on Kraken: the same letters elsewhere split like any symbol", () => {
    expect(humanPair({ venue: "binance", pair: "XXBTZUSD" })).toBe("XXBTZ/USD");
  });

  it("shows a symbol too short to split, or not a plain symbol, exactly as sent", () => {
    expect(humanPair({ venue: "kraken", pair: "" })).toBeNull();
    expect(humanPair({ venue: "kraken", pair: "ABCD" })).toBeNull();
    expect(formatPair({ venue: "kraken", pair: "ABCD" })).toBe("ABCD");
    expect(humanPair({ venue: "coinbase", pair: "BTC-" })).toBeNull();
    expect(humanPair({ venue: "coinbase", pair: "-USD" })).toBeNull();
    expect(humanPair({ venue: "coinbase", pair: "BTC-USD-PERP" })).toBeNull();
    expect(formatPair({ venue: "coinbase", pair: "BTC-USD-PERP" })).toBe("BTC-USD-PERP");
  });
});

describe("the journal's pair", () => {
  it("uses the same split as every other screen, and never echoes what is not a plain symbol", () => {
    for (const pair of ["SUIUSD", "BTCUSDT", "XBTUSD", "ETH-USD", "ETHBTC", "BTC_USDT", "XETHZUSD"]) {
      expect(plainPair(pair)).toBe(formatPair({ venue: "kraken", pair }));
    }
    expect(plainPair("ABCD")).toBe("ABCD");
    expect(plainPair("<script>")).toBe("");
    expect(plainPair("")).toBe("");
  });
});

describe("a market's one name", () => {
  it("is the venue, then the pair: the same text on every screen", () => {
    expect(formatMarket({ venue: "kraken", pair: "XXBTZUSD" })).toBe("Kraken · BTC/USD");
    expect(formatMarket({ venue: "coinbase", pair: "BTC-USD" })).toBe("Coinbase · BTC/USD");
    expect(formatMarket({ venue: "okx", pair: "BTC-USDT" })).toBe("OKX · BTC/USDT");
  });

  it("splits a bare symbol and keeps an unknown venue exactly as sent", () => {
    expect(formatMarket({ venue: "kraken", pair: "SUIUSD" })).toBe("Kraken · SUI/USD");
    expect(formatMarket({ venue: "newvenue", pair: "ABCXYZ" })).toBe("newvenue · ABC/XYZ");
    expect(formatMarket({ venue: "newvenue", pair: "ABCD" })).toBe("newvenue · ABCD");
  });

  it("names what it has when the venue or the pair is missing", () => {
    expect(formatMarket({ venue: "kraken", pair: "" })).toBe("Kraken");
    expect(formatMarket({ venue: "", pair: "BTC-USD" })).toBe("BTC/USD");
    expect(formatMarket({ venue: "", pair: "" })).toBe("");
  });
});
