/**
 * The form edits a two-average crossover whatever its averages are called
 * (M39.40): the shipped Dual moving-average starter names them `fast_sma`
 * and `slow_sma`, not the form's own `fast` and `slow`. Which average is
 * fast comes from the rules (the left side of both crossings), and a rebuild
 * keeps the pack's own names and key order.
 */
import { describe, expect, it } from "vitest";
import { buildOwnedStrategyPack, readOwnedStrategy, type OwnedStrategyFormState } from "./ownedStrategy";
import type { Pack } from "./client";

const dualMa: Pack = {
  schema_version: 1,
  id: "starter-dual-ma-crossover",
  version: "1.0.0",
  label: "Dual MA crossover (educational example)",
  author: "krellbot",
  origin: "Shipped starter example. A local copy becomes yours when you save it as a draft.",
  timeframe: "1h",
  indicators: {
    fast_sma: { fn: "sma", src: "close", len: 10 },
    slow_sma: { fn: "sma", src: "close", len: 30 },
  },
  entry: ["fast_sma", "crosses_above", "slow_sma"],
  exit: ["fast_sma", "crosses_below", "slow_sma"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};

describe("a crossover with its own average names", () => {
  it("reads into the crossover form", () => {
    const state = readOwnedStrategy(dualMa);
    expect(state).not.toBeNull();
    expect(state?.recipe).toBe("ma_cross");
    expect(state?.kind).toBe("sma");
    expect(state?.fastLength).toBe("10");
    expect(state?.length).toBe("30");
    expect(state?.entryComparison).toBe("crosses_above");
    expect(state?.exitComparison).toBe("crosses_below");
  });

  it("rebuilds the same pack when nothing changed", () => {
    const state = readOwnedStrategy(dualMa) as OwnedStrategyFormState;
    expect(buildOwnedStrategyPack(state, dualMa)).toEqual(dualMa);
    expect(JSON.stringify(buildOwnedStrategyPack(state, dualMa))).toBe(JSON.stringify(dualMa));
  });

  it("keeps the names when a length changes", () => {
    const state = readOwnedStrategy(dualMa) as OwnedStrategyFormState;
    const pack = buildOwnedStrategyPack({ ...state, fastLength: "12", kind: "ema" }, dualMa) as Pack;
    expect(pack.indicators).toEqual({
      fast_sma: { fn: "ema", src: "close", len: 12 },
      slow_sma: { fn: "ema", src: "close", len: 30 },
    });
    expect(pack.entry).toEqual(["fast_sma", "crosses_above", "slow_sma"]);
    expect(pack.exit).toEqual(["fast_sma", "crosses_below", "slow_sma"]);
  });

  it("finds the fast average from the rules, not from key order", () => {
    const reversed: Pack = {
      ...dualMa,
      indicators: {
        slow_sma: { fn: "sma", src: "close", len: 30 },
        fast_sma: { fn: "sma", src: "close", len: 10 },
      },
    };
    const state = readOwnedStrategy(reversed) as OwnedStrategyFormState;
    expect(state.fastLength).toBe("10");
    expect(state.length).toBe("30");
    expect(JSON.stringify(buildOwnedStrategyPack(state, reversed))).toBe(JSON.stringify(reversed));
  });

  it("still refuses a pair that isn't a crossover of the two averages", () => {
    // One average on both sides.
    expect(
      readOwnedStrategy({
        ...dualMa,
        entry: ["fast_sma", "crosses_above", "fast_sma"],
        exit: ["fast_sma", "crosses_below", "fast_sma"],
      }),
    ).toBeNull();
    // Entry and exit cross different ways round.
    expect(
      readOwnedStrategy({ ...dualMa, exit: ["slow_sma", "crosses_below", "fast_sma"] }),
    ).toBeNull();
    // The left-hand average is not the shorter one.
    expect(
      readOwnedStrategy({
        ...dualMa,
        entry: ["slow_sma", "crosses_above", "fast_sma"],
        exit: ["slow_sma", "crosses_below", "fast_sma"],
      }),
    ).toBeNull();
    // An operand that is not one of the two averages.
    expect(readOwnedStrategy({ ...dualMa, entry: ["close", "crosses_above", "slow_sma"] })).toBeNull();
  });
});
