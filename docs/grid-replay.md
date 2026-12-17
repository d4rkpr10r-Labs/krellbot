# Replay a spot grid

For a continuing ladder, choose [Forward paper account](forward-paper.md) on the validated revision.
Submit each next closed bar, with its book for depth mode. Check the levels after each observation.

## Replay a recording

Use a copy of a spot pack for a single-market paper simulation. Change
`schema_version` to `1.1`. Keep your entry, exit, market and risk rules.
Add the following top-level field.

```json
"execution": {
  "entries": [
    {"order_type": "limit", "time_in_force": "gtc", "limit_price": "10", "weight_bps": 5000},
    {"order_type": "limit", "time_in_force": "gtc", "limit_price": "8", "weight_bps": 5000}
  ],
  "grid": {"model": "grid_cross", "sell_limits": ["12", "10"]}
}
```

Run `krellbot grid grid.json recording.json`. The command reads local JSON.
It never arms a wallet. V1 teaching packs retain their original behavior.
The grid accepts the account cap and protective stop. It refuses packs
with additional risk controls that cannot be modeled in this replay.

The recording market must match the pack. Use consecutive bars, integer
timestamps in milliseconds and decimal strings for prices, volumes and cash.
Supply at least two frames and enough bars for the indicators to warm up.

```json
{
  "venue": "kraken", "pair": "SUIUSD", "timeframe": "1h", "cash": "400", "fee_bps": 20,
  "frames": [
    {"ts_ms": 0, "open": "11", "high": "11", "low": "11", "close": "11", "volume": "30"},
    {"ts_ms": 3600000, "open": "11", "high": "11", "low": "9", "close": "11", "volume": "30"}
  ]
}
```

With a 20% account cap each buy can spend 40 including fees. A closed entry
signal rests buys below the close for the next bar. A flat signal withdraws
bids. A pack exit sells inventory at the next open. A buy at 10 has its own
sale at 12. The second level buys at 8 and sells at 10. A sold level can
bid again on a later bar. Quantity rounds down to eight decimals.

- **grid_cross** requires a strict crossing. A touch is insufficient. A
  same-bar stop wins over a profit sale. Stop distance follows the pack's
  percentage or ATR rule from the average fill. Gaps through a stop use the
  lower open. Available size and the exact price sequence remain unknown.
- **depth_constrained** requires a book at every bar close. For the first
  example frame, add `"book":{"observed_at_ms":3600000,"asks":[["11","3"]],"bids":[["10","2"]]}`.
  List price and quantity in pairs, best first. Empty sides provide no size.
  A level only consumes compatible quotes. Higher bids and lower offers
  match first. A partial buy starts its own sale. A triggered stop or signal
  exit persists across frames until sold. No queue position is inferred.

Inspect `levels` for inventory, remaining orders and realized P&L after fees.
Unrealized P&L marks units at the last close before exit costs. Each
`fills` row names the zero-based bar, one-based level and remaining cash.
`sha256` separates the plan, recording, ordered decisions and cash ledger.
Replay calculates the cost of partial sales with 60 significant decimal
digits and half-even rounding. The caller's decimal settings cannot change
the level balances. Order quantities still round down to eight decimals.

## Replay in the workstation

In **Strategies**, open the 1.1 grid in **Technical JSON**, save and validate
it. In **Grid replay**, choose a local JSON recording or paste it, then select
**Replay grid**. The first result shows cash and per-level inventory. Use the
fill pages to inspect limits, stops and fees. Expand **SHA-256 digests** to
check which pack and recording produced the result. Download the result to
keep a copy before editing. Changing the pack or recording clears the result.

The workstation uses the exact saved revision. Unsaved edits, a changed
revision on disk or a draft import require validation before replay. Use
the CLI for inputs over 1 MiB or more than 50,000 frames times levels.
The simulation never arms a run or writes to the paper wallet.
