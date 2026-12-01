import { describe, expect, it } from "vitest";
import {
  addIndicatorNode,
  connectPackNodes,
  deletePackNode,
  packFromGraph,
} from "./packGraph";

// A pack's declared sweep values (`parameters`, docs/pack-format.md). Studio
// graph edits change indicators and conditions and keep every other key, so
// a Studio save never drops the declaration.
const PARAMETERS = [
  { path: "indicators.fast.len", type: "integer", values: [8, 12, 16] },
  { path: "risk.stop.pct", type: "number", values: [2.5, 5] },
];

function declaredPack(): Record<string, unknown> {
  return {
    schema_version: 1,
    id: "sweep-demo",
    version: "1.0.0",
    label: "Sweep demo",
    author: "krellbot tests",
    timeframe: "1h",
    indicators: {
      fast: { fn: "ema", src: "close", len: 12 },
      slow: { fn: "sma", src: "close", len: 50 },
    },
    entry: ["fast", "crosses_above", "slow"],
    exit: ["fast", "crosses_below", "slow"],
    risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
    markets: [{ venue: "kraken", pair: "SUIUSD" }],
    parameters: PARAMETERS,
  };
}

function okPack(result: ReturnType<typeof addIndicatorNode>): Record<string, unknown> {
  if (!result.ok) {
    throw new Error(`refused: ${result.reason}`);
  }
  return result.pack;
}

describe("Studio graph edits keep declared parameters", () => {
  it("adding an indicator node keeps them", () => {
    const next = okPack(addIndicatorNode(declaredPack()));
    expect(Object.keys(next.indicators as object)).toContain("sma3");
    expect(next.parameters).toEqual(PARAMETERS);
  });

  it("connecting an indicator keeps them", () => {
    const added = okPack(addIndicatorNode(declaredPack()));
    const next = okPack(connectPackNodes(added, "sma3", "exit"));
    expect(JSON.stringify(next.exit)).toContain("sma3");
    expect(next.parameters).toEqual(PARAMETERS);
  });

  it("deleting an indicator keeps them, even one a path names", () => {
    const added = okPack(addIndicatorNode(declaredPack()));
    expect(okPack(deletePackNode(added, "sma3")).parameters).toEqual(PARAMETERS);
    // The declaration stays as written; Validate then names the stranded path.
    const stranded = okPack(deletePackNode(declaredPack(), "fast"));
    expect(Object.keys(stranded.indicators as object)).toEqual(["slow"]);
    expect(stranded.parameters).toEqual(PARAMETERS);
  });

  it("rebuilding a pack from the graph keeps them", () => {
    const base = declaredPack();
    const next = packFromGraph({
      base,
      indicators: base.indicators as Parameters<typeof packFromGraph>[0]["indicators"],
      edges: [
        { source: "fast", target: "entry" },
        { source: "slow", target: "exit" },
      ],
    });
    expect(next.parameters).toEqual(PARAMETERS);
    expect(next.risk).toEqual(base.risk);
  });
});
