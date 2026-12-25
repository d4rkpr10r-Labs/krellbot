# Replay a paper basket

A 1.1 spot plan can describe a target-weight basket of up to four markets
that share one cash balance. The basket replay engine simulates it on
recordings you supply. The engine is the library function
`krellbot.application.basket.replay_basket(plan, recording)`. No screen,
route or command runs it yet.

Start from a copy of a rebalance pack. Change `schema_version` to `1.1`.
Keep your indicators, entry and exit. Use the account cap and a percentage
stop as the only risk rules. Replace the markets and mode, and add the
execution object.

```json
"markets": [
  {"venue": "kraken", "pair": "BTCUSD"},
  {"venue": "kraken", "pair": "ETHUSD"}
],
"mode": {
  "kind": "rebalance",
  "threshold_pct": 0.05,
  "targets": [
    {"symbol": "BTC", "weight_pct": 50},
    {"symbol": "ETH", "weight_pct": 30},
    {"symbol": "USD", "weight_pct": 20}
  ]
},
"risk": {"max_account_pct": 80, "stop": {"type": "pct", "pct": 20}},
"execution": {
  "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
  "basket": {"signal_pair": "BTCUSD", "model": "next_open"}
}
```

Validate accepts the plan. The paper engine cannot arm or backtest it, so
it stays inspection-only. A basket needs a rebalance mode, one
immediate-or-cancel market entry with all 10,000 basis points, a signal
pair that is one of its markets and one venue for every market. Each
symbol appears once, and the weights total exactly 100. The ±0.01 that
other rebalance packs allow is refused. A basket cannot combine with a
schedule, the limit model, time exits, take profits, a trailing stop,
other protections or a grid.

The replay checks the rest. Name each asset as its pair reads, so Kraken's
`XBTUSD` is `BTC`. Every pair must name a different asset in the same quote
currency. A basket in USD cannot count USDT as USD. Target every market's
asset. You may also target the quote currency as cash. Leave it out to
target no cash. The asset weights must fit within `risk.max_account_pct`.

The recording has `venue`, `timeframe`, `cash` as a decimal string,
`fee_bps` as an integer from 0 to 9,999, and `series`. `series` holds one
frame list per pair in the [grid replay candle format](grid-replay.md),
without books. Every list has the same timestamps, 2–100,000 frames and
enough bars for the indicators to warm up. Optional `frozen_ms` lists
recorded timestamps where buying is refused. Every frame is checked before
the replay starts.

```json
{
  "venue": "kraken", "timeframe": "1h", "cash": "1000", "fee_bps": 40,
  "series": {
    "BTCUSD": [
      {"ts_ms": 0, "open": "10", "high": "10", "low": "10", "close": "10", "volume": "1000"},
      {"ts_ms": 3600000, "open": "10", "high": "11", "low": "9", "close": "10", "volume": "1000"}
    ],
    "ETHUSD": [
      {"ts_ms": 0, "open": "5", "high": "5", "low": "5", "close": "5", "volume": "1000"},
      {"ts_ms": 3600000, "open": "5", "high": "5", "low": "5", "close": "5", "volume": "1000"}
    ]
  }
}
```

The signal pair drives the whole basket. Its closed bar decides what every
market does at the next open.

- **Entry signal.** Drift is the largest gap, in percentage points, between
  a weight and its target, cash included. When drift at the open exceeds
  `threshold_pct`, the basket rebalances. It first solves exactly how much
  equity remains after the fees on the trades it needs. It sells every
  excess, then buys every shortfall in symbol order. Quantities round down
  to whole lots of 0.00000001, so no sale exceeds the holding and no
  purchase spends more than the cash on hand. Without a cash target, the
  last purchase absorbs what rounding left short.
- **Exit signal.** The whole basket sells at the open.
- **Stops.** Each purchase sets a stop at the pack's percentage below its
  price, rounded down to 12 decimals. One stop covers an asset's whole
  holding. A later purchase can raise it but never lowers it. A stop that
  rounds to zero, or a 100% stop, never triggers. A stop reached
  by a bar's low sells the whole holding at the lower of the stop and the
  open. It takes priority over the bar's signal, also on the bar that
  bought. A later entry signal can buy again.
- **Frozen bars.** On a frozen bar, sales, stops and exits still run but
  no purchase does.

A warm-up or flat signal trades nothing, although stops still run. The
last bar's close values the basket. Its signal is never traded.

Inspect `weights` for each quantity, target and weight at the last close,
and each asset's stop. `within_tolerance` says whether every weight is
within the band then. Stops, a freeze, rounding or a move since the open
can leave it outside. Each `fills` row names the zero-based bar, the side,
quantity, price, fee, the cash left and a reason: `rebalance`, `stop` or
`signal_exit`. Each `decisions` row gives the signal and the bar's
outcome: `warmup`, `flat`, `within_band`, `rebalance`, `frozen` (a
purchase was refused), `stop` or `exit`. It also gives the drift at the
open on entry bars, the drift at the close, and the cash and equity at the
close. Cash rebuilt
from `starting_cash` and each fill's amount and fee equals the ledger
exactly. `sha256` separates the plan, recording, ordered decisions and cash
ledger.

The ledger never rounds. A replay whose amounts need more than 60
significant digits stops with an error, such as one swinging between
the smallest and largest recordable prices. Drift and weights are measured
to 60 significant digits. A replay that would record more than 100,000
fills stops with an error. Every refusal is a `ValueError` with one fixed
message that never repeats the input. The replay adds no slippage and
ignores venue minimum order sizes, lot steps and price ticks. Available
size is unknown. Its results describe your recordings under these rules.
They are not market performance.

The simulation starts from the recording's cash. It saves nothing, never
arms a run and never reads or writes a paper wallet.
