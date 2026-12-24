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

Use integer UTC milliseconds and decimal strings. True, false, NaN, Infinity and exponents are refused. Each row records the bar start, the time the reply arrived and the USD close. A bar starts on its interval: a whole UTC hour, four hours or day. Record bars as the engine loads them: only bars that had closed when the request began. Each revision keeps its own receipt time.

A bar counts only once it has closed and was received by the source time and strictly before the decision. A row received before its bar closed stays provisional. Waiting never makes it a close. The newest bar is used, at its latest revision known then. A later revision has no effect.

Supported proxies are Kraken BTCUSD or XBTUSD and Coinbase BTC-USD at 1h, 4h or 1d.

For a decision at 1796256000101 and a source time of 1796256000100, the example close was available.

## Rows after the limit

The limit is the source time or one millisecond before the decision, whichever is earlier. A reading's limit time is its capture time. A spot row's is its receipt time.

- A row dated after the limit is ignored, whatever else it holds. It does not count toward any limit.
- A row whose own time cannot be read cannot be placed before or after the limit, so the whole input is refused.
- Every row at or before the limit is fully checked, including earlier readings and provisional bars.
- At most 10,000 readings and 100,000 spot rows may be at or before the limit.

Refusing a row that cannot be placed is the one way later data can affect a call. If that row was in fact written after the decision, it still stops the call. It can only stop it: no value from that row ever reaches a probability or a skip.

## The probe

The v1 probe gives 60% YES on the favorable side of the strike, 40% on the other side and 50% on equality. The threshold is strict: `above` means a close greater than the strike and `below` means a close less than it. A contract that pays on "$X or above" cannot be expressed. It is an uncalibrated probe with fixed numbers. It makes no claim of forecast skill, and its output says nothing about market performance or returns.

## Named skips

Nothing is guessed. Malformed input always raises `ValueError`, and it is checked before any skip. When `bind` cannot bind a reading, it then raises `Skip`, a kind of `ValueError`, with one of these reasons: `unknown_reference`, `no_contract_observation`, `ambiguous_contract_observation` (two readings at the same capture time), `outcome_token_mismatch` (well-formed Polymarket tokens that differ between readings or from the book; a reading or book with no well-formed token identity is malformed), `outcome_known`, `not_open`, `before_open_time`, `past_close_time`, `unsupported_payoff`, `combination_market`, `settlement_bounds_unsupported`, `stale_contract_observation` (a market reading more than 60 seconds older than the decision) or `missing_rules`.

`forecast` never raises `Skip`. It returns no probability and one of these `skip_reason` values: `unknown_reference` (only for a binding that `bind` would refuse), `past_cutoff`, `ambiguous_publication` (different rows for the bar and receipt time it would use; identical copies are one row), `no_available_close` or `stale_close` (a close more than one interval older than the decision). It refuses a binding whose reading was captured after the source time, or at or after the decision.
