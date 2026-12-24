# Replay a spot grid

A 1.1 spot plan can describe a grid for one market. The grid replay engine
simulates it on a recording you supply. It is a library function,
`krellbot.execution.grid.replay_grid(plan, recording)`. No page or route
calls it yet, so you cannot run a grid from the workstation today.

Start from a copy of a spot pack. Change `schema_version` to `1.1`. Keep
your entry, exit, market and risk rules. Add the following top-level field.

```json
"execution": {
  "entries": [
    {"order_type": "limit", "time_in_force": "gtc", "limit_price": "10", "weight_bps": 5000},
    {"order_type": "limit", "time_in_force": "gtc", "limit_price": "8", "weight_bps": 5000}
  ],
  "grid": {"model": "grid_cross", "sell_limits": ["12", "10"]}
}
```

Validate accepts the plan. The paper engine cannot arm or backtest it, so
it stays inspection-only. V1 teaching packs keep their original behavior.
The grid accepts the account cap and protective stop. It refuses packs
with other risk controls that the replay cannot model.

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
  A level only consumes compatible quotes, at their quoted prices. Higher
  bids and lower offers match first. A partial buy starts its own sale. A
  stop triggers when the bar's low or the best bid reaches it. It sells
  into observed bids at no more than the stop. A triggered stop or signal
  exit persists across frames until sold. No queue position is inferred.

Inspect `levels` for inventory, remaining orders and realized P&L after fees.
Unrealized P&L marks units at the last close before exit costs. Each
`fills` row names the zero-based bar, one-based level and remaining cash.
`sha256` separates the plan, recording, ordered decisions and cash ledger.

The replay adds no slippage and ignores venue minimum order sizes and lot
steps. Its results describe your recording under these rules. They are not
market performance.
