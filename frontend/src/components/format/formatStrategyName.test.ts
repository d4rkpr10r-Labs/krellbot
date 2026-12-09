import { describe, expect, it } from "vitest";
import { CONSUMER_STARTER_CARDS } from "../../features/strategies/consumerStarterCopy";
import { formatStrategyName } from "./strategyName";

describe("a strategy's one name", () => {
  it("names each shipped starter by its title, whichever label a read carries", () => {
    // The pack's own label, the catalogue's label and no label at all: one name.
    expect(formatStrategyName("starter-dual-ma-crossover", "Dual MA crossover (educational example)")).toBe(
      "Dual moving average",
    );
    expect(formatStrategyName("starter-dual-ma-crossover", "Dual moving-average crossover")).toBe(
      "Dual moving average",
    );
    expect(formatStrategyName("starter-dual-ma-crossover")).toBe("Dual moving average");
    expect(formatStrategyName("starter-mean-reversion-band", "Mean reversion band")).toBe("Mean reversion");
    expect(formatStrategyName("starter-range-breakout", null)).toBe("Range breakout");
  });

  it("takes the starter titles from the starter copy, never a second list", () => {
    for (const [id, card] of Object.entries(CONSUMER_STARTER_CARDS)) {
      expect(formatStrategyName(id)).toBe(card.title);
    }
  });

  it("names any other strategy by its own label, without the educational-example suffix", () => {
    expect(formatStrategyName("trend", "Trend follow")).toBe("Trend follow");
    expect(formatStrategyName("mode-dca", "DCA")).toBe("DCA");
    expect(formatStrategyName("mine", "My crossover (educational example)")).toBe("My crossover");
    expect(formatStrategyName("mine", "  Spaced label  ")).toBe("Spaced label");
  });

  it("shows the slug when nothing human is known, never an invented name", () => {
    expect(formatStrategyName("sma-cross")).toBe("sma-cross");
    expect(formatStrategyName("sma-cross", "")).toBe("sma-cross");
    expect(formatStrategyName("sma-cross", "   ")).toBe("sma-cross");
    expect(formatStrategyName("sma-cross", "(educational example)")).toBe("sma-cross");
  });

  it("is empty when neither a slug nor a label is known, so the caller says what it can't read", () => {
    expect(formatStrategyName("")).toBe("");
    expect(formatStrategyName(null, null)).toBe("");
    expect(formatStrategyName(undefined, "Trend follow")).toBe("Trend follow");
  });

  it("never matches an inherited property name as a starter", () => {
    expect(formatStrategyName("constructor")).toBe("constructor");
    expect(formatStrategyName("__proto__", "Mine")).toBe("Mine");
  });
});
