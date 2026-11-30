import { describe, expect, it } from "vitest";
import { conditionSentence, explainPack } from "./explainPack";

/**
 * A rule's operands read as plain words (M40.9): a number is just the
 * number, and "volume" is the bar's traded volume (`pack/evaluate` reads
 * `candles[i].volume`), not a price.
 */
function entrySentence(entry: unknown): string {
  const pack = {
    schema_version: 1,
    id: "plain-operands",
    timeframe: "1h",
    indicators: { sma20: { fn: "sma", src: "close", len: 20 } },
    entry,
    exit: ["close", "<", "sma20"],
    risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
    markets: [{ venue: "kraken", pair: "SUIUSD" }],
  };
  return conditionSentence(explainPack(JSON.stringify(pack), "rev-plain").entry);
}

describe("a rule's operands in plain words", () => {
  it("says the bar's volume, not a volume price, and a number without 'the fixed number'", () => {
    expect(entrySentence(["volume", ">", 150])).toBe("the volume is greater than 150.");
  });

  it("names a number on either side by itself", () => {
    expect(entrySentence([150, "<", "close"])).toBe("150 is less than the close price.");
    expect(entrySentence(["sma20", ">=", 0.5])).toBe('the indicator "sma20" is at least 0.5.');
    expect(entrySentence(["close", "crosses_above", -2])).toBe("the close price crosses above -2.");
  });

  it("keeps a price field's name with 'price'", () => {
    for (const field of ["open", "high", "low", "close"]) {
      expect(entrySentence([field, "<=", "sma20"])).toBe(`the ${field} price is at most the indicator "sma20".`);
    }
  });

  it("never says 'fixed number' or 'volume price' anywhere in a grouped rule", () => {
    const sentence = entrySentence({ all: [["volume", ">", 100], { any: [["close", ">", 10], ["volume", "crosses_below", 5]] }] });
    expect(sentence).toBe(
      "(the volume is greater than 100) and ((the close price is greater than 10) or (the volume crosses below 5)).",
    );
    expect(sentence).not.toMatch(/fixed number|volume price/);
  });
});
