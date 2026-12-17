import type { PredictionPack } from "./PredictionPack";

// Synthetic Kalshi-shaped observations. Only the local replay endpoint reads
// these. The provider id and book coordinates select the normal ledger rules.
const start = Date.UTC(2026, 11, 3, 12);
const market = { provider: "kalshi", market_id: "FIXTURE-RAIN-26DEC" } as const;
const level = (cents: number) => [{ price: "0." + String(cents).padStart(2, "0"), quantity: "10" }];

export const practiceRecording = {
  format: "krellbot.prediction-recording.v1", source: "Fixture", ...market,
  observations: [56, 50, 48, 47, null].map((ask, i) => {
    const at = start + i * 10_000;
    return {
      captured_at_ms: at,
      market: {
        schema_version: "1", asset_class: "event_contract",
        id: { provider: market.provider, environment: "production", market_ticker: market.market_id },
        event_ticker: "FIXTURE-RAIN", title: "Will it rain at the example station?", yes_label: "Rain",
        rules_primary: "The synthetic reading determines the result.", rules_secondary: "",
        observed_at_ms: at, open_ts_ms: start - 60_000, close_ts_ms: start + 35_000, can_close_early: false,
        provider_status: ask === null ? "finalized" : "active", lifecycle: ask === null ? "finalized" : "open",
        result: ask === null ? "no" : "", settlement_bounds: "default", is_combination: false,
        payoff: { model: "binary_unit", notional: "1", currency: "USD" },
        price_grid: { payout: "1", bands: [{ start: "0", end: "1", step: "0.01" }] },
        quantity_rule: { step: "0.01", minimum: "0.01" },
      },
      fees: ask === null ? null : { fee_type: "quadratic", multiplier: "1" },
      book: ask === null ? null : {
        observed_at_ms: at, yes_bids: level(ask - 3), yes_asks: level(ask),
        no_bids: level(100 - ask), no_asks: level(103 - ask),
      },
    };
  }),
};

export function practicePack(cents: 45 | 50): PredictionPack {
  return {
    schema_version: 2, asset_class: "event_contract", id: "fixture-" + cents + "c", market,
    forecast: { probability_yes: "0.62", source: "Synthetic rain forecast", input_version: "fixture-v1",
      as_of_ms: start - 1000, expires_at_ms: start + 60_000 },
    minimum_edge: "0.03", leg_policy: "best_edge",
    entry: { kind: "threshold", leg: "yes", max_price: "0." + cents },
    risk: { per_order_contracts: "2", per_market_capital: "10", per_run_capital: "10", max_loss: "10", max_open_markets: 1 },
  };
}
