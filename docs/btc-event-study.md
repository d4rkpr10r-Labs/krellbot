# BTC threshold research

Use the research-only BTC family to ask whether a spot observation was available when an event decision was made. This is a library step only. No route, page or run uses it yet.

A spot proxy can inform a forecast. It never decides venue settlement. Check the settlement rules before you assign a reference index, strike, direction and UTC cutoff. A digest records which terms were used. It does not certify your reading of them.

## Point-in-time input

The Python module `krellbot.application.btc_events` provides `bind(recording, mapping, decision_ms=..., as_of_ms=...)` and `forecast(contract, stream, decision_ms=..., as_of_ms=...)`. Use the same decision and source clocks for both.

The recording is a Kalshi or Polymarket recording, for example one the capture archive returns for a watched contract. `bind` uses the latest reading captured no later than the source time and strictly before the decision. Later readings never change it. The binding holds your mapping and the reading's market, source, event, close time and payout currency. It also holds the reading's rule digest, which is the same digest the capture archive stores for that reading, and the reading's own digest. One digest covers all of these, so a changed term is a different contract.

A synthetic mapping and matching spot stream look like this.

```json
{
  "reference": "Synthetic BTC/USD test index", "timezone": "UTC",
  "cutoff_ms": 1796256001800, "comparison": "above", "strike_usd": "100",
  "venue": "kraken", "pair": "BTCUSD", "timeframe": "1h"
}
```

```json
{
  "venue": "kraken", "pair": "BTCUSD", "timeframe": "1h",
  "candles": [{"ts_ms": 1796252400000, "received_ms": 1796256000005, "close": "101"}]
}
```

Use integer UTC milliseconds and decimal strings. True, false, NaN, Infinity and exponents are refused. Each row records the bar start, the time the reply arrived and the USD close. Record bars as the engine loads them: only bars that had closed when the request began. Each revision keeps its own receipt time.

A bar counts only once it has closed and was received by the source time and strictly before the decision. A row received before its bar closed stays provisional. Waiting never makes it a close. The latest revision known then is used, and a later revision has no effect. Supported proxies are Kraken BTCUSD or XBTUSD and Coinbase BTC-USD at 1h, 4h or 1d.

For a decision at 1796256000101 and a source time of 1796256000100, the example close was available.

## The probe

The v1 probe gives 60% YES on the favorable side of the strike, 40% on the other side and 50% on equality. It is an uncalibrated probe with fixed numbers. It makes no claim of forecast skill, and its output says nothing about market performance or returns.

## Named skips

Nothing is guessed. When `bind` cannot bind a reading, it raises `Skip` with one of these reasons: `unknown_reference`, `no_contract_observation`, `ambiguous_contract_observation` (two readings at the same capture time), `outcome_token_mismatch` (Polymarket tokens that differ between readings or from the book), `outcome_known`, `not_open`, `before_open_time`, `past_close_time`, `unsupported_payoff`, `combination_market`, `settlement_bounds_unsupported`, `stale_contract_observation` (a market reading more than 60 seconds older than the decision) or `missing_rules`.

`forecast` returns no probability and one of these `skip_reason` values: `past_cutoff`, `ambiguous_publication` (two rows for one bar with the same receipt time), `no_available_close` or `stale_close` (a close more than one interval older than the decision).

Any other malformed input raises `ValueError`.
