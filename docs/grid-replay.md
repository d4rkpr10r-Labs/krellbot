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
A recording holds at most 100,000 frames and 1,000,000 book rows in all.
Every frame and book is checked before the replay starts.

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
bids. A buy at 10 has its own sale at 12. The second level buys at 8 and
sells at 10. A sold level can bid again on a later bar. While any level has
stop or exit units left to sell, no level buys. Quantity rounds down to
eight decimals.

- **grid_cross** requires a strict crossing. A touch is insufficient. A
  same-bar stop wins over a profit sale, also on the bar that bought. Stop
  distance follows the pack's percentage or ATR rule from the fill. Gaps
  through a stop use the lower open. A pack exit sells at the next open.
  Available size and the exact price sequence remain unknown.
- **depth_constrained** requires a book at every bar close. For the first
  example frame, add `"book":{"observed_at_ms":3600000,"asks":[["11","3"]],"bids":[["10","2"]]}`.
  List price and quantity in pairs, best first. Empty sides provide no size.
  A resting buy or profit sale fills at its own limit. Recorded asks at or
  below the buy, or bids at or above the sale, only decide whether it fills
  and cap its size. Higher bids and lower offers match first. Only pack
  exits and stops sell at recorded bid prices. A pack exit sells into the
  next bar's closing bids. A stop triggers when the bar's low or the best
  bid reaches it, also on the bar that bought. It sells into recorded bids
  at no more than the stop. A triggered stop or pack exit persists across
  frames until sold. A later pack exit leaves a triggered stop in place. A
  pending pack exit becomes a stop if the stop triggers. A partial buy
  starts a sale for the filled units only. Its unfilled part is cancelled,
  and the level bids again after it sells out. Size taken at a price stays
  spent in later frames while that price is shown. A smaller shown size
  lowers what stays spent, so only a later increase is new size. A price
  that disappears inside the shown rows resets. One beyond the deepest shown
  row stays spent. A frame with no rows on a side clears that side's spent
  size. No queue position is inferred.

Inspect `levels` for inventory, remaining orders and realized P&L after fees.
Unrealized P&L marks units at the last close before exit costs. Each
`fills` row names the zero-based bar, one-based level and remaining cash.
`sha256` separates the plan, recording, ordered decisions and cash ledger.

A replay that would record more than 100,000 fills stops with an error.
The replay adds no slippage and ignores venue minimum order sizes and lot
steps. Its results describe your recording under these rules. They are not
market performance.
