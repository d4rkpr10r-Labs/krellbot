/**
 * A saved pack's markets are explained against the registry it selects:
 * registry v2 admits exactly one Hyperliquid UBTC-USDC or HollaEx BTC-USDT
 * market, and the original registry admits neither.
 */
import { expect, it } from "vitest";
import { explainPack } from "./explainPack";

const BASE = {
  schema_version: 1,
  id: "public-trend",
  version: "1.0.0",
  label: "Public trend",
  author: "local",
  timeframe: "1h",
  indicators: { ma: { fn: "sma", src: "close", len: 20 } },
  entry: ["close", ">", "ma"],
  exit: ["close", "<", "ma"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
};

function markets(pack: Record<string, unknown>) {
  return explainPack(JSON.stringify({ ...BASE, ...pack }), "rev").markets;
}

it.each([
  ["hyperliquid", "UBTC-USDC"],
  ["hollaex", "BTC-USDT"],
])("explains the registry v2 %s market as supported", (venue, pair) => {
  expect(markets({ venue_registry_version: 2, markets: [{ venue, pair }] })).toEqual([
    { venue, pair, supported: true, text: `${venue}: ${pair}` },
  ]);
});

it.each([
  ["without the registry selector", { markets: [{ venue: "hyperliquid", pair: "UBTC-USDC" }] }],
  ["with another pair", { venue_registry_version: 2, markets: [{ venue: "hollaex", pair: "ETH-USDT" }] }],
  ["with an original venue", { venue_registry_version: 2, markets: [{ venue: "kraken", pair: "XXBTZUSD" }] }],
  ["with a second market", { venue_registry_version: 2, markets: [{ venue: "hyperliquid", pair: "UBTC-USDC" }, { venue: "kraken", pair: "XXBTZUSD" }] }],
  ["with a registry the server refuses", { venue_registry_version: 1, markets: [{ venue: "kraken", pair: "XXBTZUSD" }] }],
  ["with a registry written as text", { venue_registry_version: "2", markets: [{ venue: "hollaex", pair: "BTC-USDT" }] }],
])("reports a market the server would refuse %s as unsupported", (_case, pack) => {
  const explained = markets(pack);
  expect(explained.some((market) => !market.supported)).toBe(true);
  expect(explainPack(JSON.stringify({ ...BASE, ...pack }), "rev").hasUnknowns).toBe(true);
});

it("explains an original venue as before when no registry is selected", () => {
  expect(markets({ markets: [{ venue: "kraken", pair: "XXBTZUSD" }] })).toEqual([
    { venue: "kraken", pair: "XXBTZUSD", supported: true, text: "kraken: XXBTZUSD" },
  ]);
});
