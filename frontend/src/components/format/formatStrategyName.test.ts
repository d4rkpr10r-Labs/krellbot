import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { CONSUMER_STARTER_CARDS } from "../../features/strategies/consumerStarterCopy";
import { formatStrategyName } from "./strategyName";

/** The engine's own shipped starters: the catalogue's label and the pack file's label for each. */
const EXAMPLES = resolve(__dirname, "../../../../src/krellbot/packs/examples");
type CatalogueRow = { id: string; file: string; label: string };
const SHIPPED = (
  JSON.parse(readFileSync(resolve(EXAMPLES, "catalogue.json"), "utf8")) as { examples: CatalogueRow[] }
).examples.map((row) => ({
  id: row.id,
  catalogueLabel: row.label,
  packLabel: (JSON.parse(readFileSync(resolve(EXAMPLES, row.file), "utf8")) as { label: string }).label,
}));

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

  it("names each shipped starter by its title under both labels the engine ships it with", () => {
    const carded = SHIPPED.filter((starter) => Object.hasOwn(CONSUMER_STARTER_CARDS, starter.id));
    expect(carded.length).toBe(Object.keys(CONSUMER_STARTER_CARDS).length);
    for (const starter of carded) {
      const title = CONSUMER_STARTER_CARDS[starter.id].title;
      expect(formatStrategyName(starter.id, starter.packLabel)).toBe(title);
      expect(formatStrategyName(starter.id, starter.catalogueLabel)).toBe(title);
    }
  });

  it("names a starter the person saved under a name of their own by that name, never the starter's title", () => {
    // A starter saved under the person's own name keeps the starter's id; the name is theirs.
    expect(formatStrategyName("starter-dual-ma-crossover", "My BTC 10/30")).toBe("My BTC 10/30");
    expect(formatStrategyName("starter-range-breakout", "  Breakout, tighter stop  ")).toBe("Breakout, tighter stop");
    expect(formatStrategyName("starter-mean-reversion-band", "Dip buyer (educational example)")).toBe("Dip buyer");
  });

  it("gives two differently named revisions of one starter two names", () => {
    const first = formatStrategyName("starter-dual-ma-crossover", "My BTC 10/30");
    const second = formatStrategyName("starter-dual-ma-crossover", "My ETH 5/20");
    expect(first).toBe("My BTC 10/30");
    expect(second).toBe("My ETH 5/20");
  });

  it("reads a label that is only the starter's id, or only the educational suffix, as no label", () => {
    expect(formatStrategyName("starter-dual-ma-crossover", "starter-dual-ma-crossover")).toBe("Dual moving average");
    expect(formatStrategyName("starter-dual-ma-crossover", "  ")).toBe("Dual moving average");
    expect(formatStrategyName("starter-range-breakout", "(educational example)")).toBe("Range breakout");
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
