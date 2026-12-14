# BTC threshold research

Use the research-only BTC family to ask whether a spot observation was available when an event decision was made. A spot proxy cannot determine venue settlement. Check the settlement rules before assigning a reference index, strike, direction and UTC cutoff. An exact rule digest records which terms were used. It does not certify an operator's interpretation.

## Point-in-time input

The Python module `krellbot.application.btc_events` provides `bind(recording, mapping, decision_ms=..., as_of_ms=...)` and `forecast(contract, stream, decision_ms=..., as_of_ms=...)`. Use the same decision and source clocks for both. The recording contains a Kalshi or Polymarket market observation captured no later than source time and strictly before the decision. Its event identity, close time, payout currency and written rules become part of the binding.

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

Use integer UTC milliseconds. Each row records bar start, actual receipt time and a decimal USD close. Multiple revisions keep their separate receipt times. Only closed bars received by source time and strictly before the decision qualify. A provisional row never becomes a final close by waiting. Equal receipt timestamps for the same bar are ambiguous. Supported proxies are Kraken BTCUSD or XBTUSD and Coinbase BTC-USD at 1h, 4h or 1d.

For a decision at 1796256000101 and an as-of time of 1796256000100, the example close was available. A later revision has no effect on that decision. The v1 probe assigns 60% YES for the favorable side of the strike, 40% on the other side and 50% on equality. These are fixed research assumptions with no claim of forecast skill. Stale or missing closes and decisions at or beyond contract close or reference cutoff have no probability.
