# Rebalance a shared paper basket

For a continuing wallet, choose [Forward paper account](forward-paper.md#basket-accounts) on the
validated revision. Supply one aligned candle per asset on each step. A missing leg leaves the
wallet unchanged.

## Check the allocation

For a complete draft, choose **Strategies → Paper plan examples → Basket**.
If assembling a document manually, use the reserved `"id": "mode-rebalance"`
and a nonempty public `origin` identifying the source. The account cap must
cover the entire non-cash target. For example, 50% BTC and 30% ETH need an
account cap of at least 80%.

Validation checks market identity before requesting a recording. A target
must identify each asset once, with an optional cash target in the one quote
currency. Kraken XBTUSD and XXBTZUSD represent the same BTC holding. Do not
use both as separate assets. Spell an ambiguous pair with a dash, such as
SHIB-USD. Execution needs exactly 100% at 60-digit execution precision, including cash. Only the
original v1 teaching mode allows a rounding tolerance in its metadata.

## Replay a recording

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
Replay computes drift and final weights with 60 significant decimal digits
and half-even rounding. Changing the caller's decimal settings leaves those
values and their hashes unchanged.

## Replay a saved basket

In **Strategies**, save and validate the 1.1 basket in **Technical JSON**.
Under **Basket replay**, select a recording file or paste its JSON and
choose **Replay basket**. The workstation compares actual closing weights
to the targets and reports whether the allocation met the drift band.
Inspect the final decision, asset quantities, stops, fees and remaining
cash. Expand the digest section before downloading a result. Changing the
recording or editing the saved pack clears the previous result.

Only the recorded freeze scenario affects this independent simulation.
No open positions or cash are borrowed from a paper run. The workstation
accepts recordings up to 1 MiB and 50,000 bars across all series. The CLI
accepts larger files.
