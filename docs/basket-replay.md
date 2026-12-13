# Rebalance a shared paper basket

Use `krellbot basket basket.json prices.json` to simulate an allocation in
one isolated paper wallet. The command cannot arm a pack or change a
connected account.

Start with a copy of the Rebalance teaching pack. Keep its ID, indicators,
entry and exit. Set `schema_version` to `1.1`, use a percentage stop and
choose a `risk.max_account_pct` of at least 80 for the example below. Replace
the market and mode sections and add the execution object.

```json
"markets": [
  {"venue":"kraken","pair":"BTCUSD"},
  {"venue":"kraken","pair":"ETHUSD"}
],
"mode": {
  "kind":"rebalance",
  "threshold_pct":0.05,
  "targets":[
    {"symbol":"BTC","weight_pct":50},
    {"symbol":"ETH","weight_pct":30},
    {"symbol":"USD","weight_pct":20}
  ]
},
"execution": {
  "entries":[{"order_type":"market","time_in_force":"ioc","weight_bps":10000}],
  "basket":{"signal_pair":"BTCUSD","model":"next_open"}
}
```

The signal pair drives the whole basket. When its entry rule holds, the next
open is eligible to rebalance. A maximum drift above 0.05 percentage points
triggers a sale of excess quantities before any purchases. An exit signal
sells the entire basket. An asset's protective stop can sell it earlier.

Each recording has `venue`, `timeframe`, `cash` as a decimal string,
`fee_bps` as an integer, and `series`. In `series`, supply one array per
pair using the [grid replay candle format](grid-replay.md). All bars must
align. Include enough history for the signal indicators. Optional
`frozen_ms` is an array of recorded frame timestamps where buying is
prohibited. This lets you test a freeze in a disconnected experiment.

Target weights must sum to 100%. Omit the cash symbol to target zero cash.
Use a single venue and a single quote currency. A basket with USD cannot
treat USDT as USD. The replay assumes whole market fills at the open with
commission applied to each leg. Quantities round down to eight decimal
places. Available size and intrabar ordering remain unknown.

Inspect `weights` for actual and target percentages at the last close.
`within_tolerance` reports the measured result, including any effect of
stops, a freeze, rounding or a price move since the open. The ordered
`fills` include the remaining cash after each debit or credit. The receipt
includes separate pack, recording, decision and ledger hashes.
