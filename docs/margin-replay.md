# Replay an isolated short or perpetual

A 1.1 spot plan can describe one isolated margin position: a linear
perpetual, long or short, or a spot margin short. The margin replay engine
simulates it on recordings you supply. Run it from **Strategies** (see
[Replay in the workstation](#replay-in-the-workstation)). The engine is the
library function
`krellbot.application.margin_replay.replay_margin(plan, recording)`.

Start from a copy of a single-market pack. Change `schema_version` to
`1.1`. Keep your timeframe, indicators, entry and exit: the entry rule
opens the position on its side, long or short, and the exit rule closes
it. Use the account cap and a percentage stop as the only risk rules.
Remove `mode` and add the execution object. **Strategies → Plan examples**
also opens a borrowed short and a long and a short perpetual as drafts
([plan examples](trading-modes.md#start-from-a-plan-example)).

```json
"markets": [{"venue": "binance", "pair": "BTCUSDT"}],
"risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 10}},
"execution": {
  "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
  "margin": {
    "product": "linear_perpetual",
    "side": "short",
    "leverage": 4,
    "collateral": "isolated",
    "model": "isolated_mark"
  }
}
```

Validate accepts the plan. The paper engine cannot arm or backtest it, and
Run cannot open it. Strategies replays it and runs it in a
[forward paper account](forward-paper.md). `product` is
`linear_perpetual`, with `side` `long` or `short`, or `spot_margin_short`,
whose side is `short`. `leverage` is an integer from 1 to 100, and
`collateral` is `isolated`. The plan trades exactly one market with one
immediate-or-cancel market entry holding all 10,000 basis points. It
cannot combine with a mode, a schedule, the limit model, time exits, take
profits, a trailing stop, other protections, a grid or a basket.

## The recording

The recording has `venue`, `pair`, `timeframe`, `cash` as a decimal
string, `fee_bps` as an integer from 0 to 9,999, `frames`, `marks`,
`instrument` and `rates`. Its venue, pair and timeframe must match the
plan's. `frames` holds the trade candles in the
[grid replay candle format](grid-replay.md), without books: 2–100,000
consecutive bars. `marks` holds the venue's mark price candles in the same
format, with the same timestamps. For a spot margin short, use the price
the venue's margin level uses. The replay ignores the marks' volume, so
write `"0"` where the venue publishes none. Optional `frozen_ms` lists
recorded timestamps where an entry is refused.

`instrument` holds the contract terms from the venue's public
documentation:

- `venue`, `pair` and `product` repeat the recording's and the plan's.
- `quote` is the pair's quote currency. The contract settles in it: only
  linear contracts settled in the quote currency are supported.
- `lot` is the quantity step in base units, a positive decimal string. A
  contract of 0.001 BTC traded in whole contracts has a lot of `"0.001"`.
- `max_leverage` is the venue's highest leverage for the position, an
  integer from the plan's leverage to 1,000.
- `maintenance_bps` is the maintenance margin rate in basis points. Times
  the leverage it stays below 10,000, so a new position starts above
  maintenance. For a spot margin short, use the liquidation margin level
  minus one: a level of 1.1 is 1,000.
- `liquidation_fee_bps` is the liquidation fee on notional, from 0 to
  9,999. For a venue that keeps all the collateral left at liquidation,
  set it to at least `maintenance_bps`, which this range always allows.
  A liquidation fills where the collateral is at most quantity × price ×
  maintenance rate, so that fee takes all of it.
- `rate_period_bars` counts the bars between carry times, from 1 to
  1,000,000.
- `first_rate_ms` is the first carry time: the opening time of a bar in
  the first period.
- `source` is `"public_recording"`.

Krellbot checks these terms against each other and the plan. It cannot
verify where they came from, or that the venue offers you the product.

`rates` has one row for each carry time from `first_rate_ms` to the last
bar, in order, such as `{"ts_ms": 0, "rate": "0.0001"}`. A rate is a
decimal string with at most 12 decimals, and its size is below 1. A
perpetual's funding rate may start with `-`. A borrow rate is never
negative. Carry settles at most once per bar. When the venue charges more
often, such as hourly interest on 4h bars, sum the rates due in each bar
into one rate for that bar. When no carry time falls inside the
recording, the list is empty. Every frame, mark, term and rate is checked
before the replay starts. Warm-up is not checked: until the indicators
have values, each bar reads `warmup` and trades nothing.

This recording matches the plan above. Its terms are illustrative, not any
venue's. It shows the format only, and two bars give only one decision.

```json
{
  "venue": "binance", "pair": "BTCUSDT", "timeframe": "1h", "cash": "1000", "fee_bps": 5,
  "frames": [
    {"ts_ms": 0, "open": "100", "high": "101", "low": "99", "close": "100", "volume": "12"},
    {"ts_ms": 3600000, "open": "100", "high": "102", "low": "99", "close": "101", "volume": "9"}
  ],
  "marks": [
    {"ts_ms": 0, "open": "100", "high": "101", "low": "99", "close": "100", "volume": "0"},
    {"ts_ms": 3600000, "open": "100", "high": "101.5", "low": "99.5", "close": "101", "volume": "0"}
  ],
  "instrument": {
    "venue": "binance", "pair": "BTCUSDT", "product": "linear_perpetual", "quote": "USDT",
    "lot": "0.001", "max_leverage": 20, "maintenance_bps": 50, "liquidation_fee_bps": 125,
    "rate_period_bars": 8, "first_rate_ms": 0, "source": "public_recording"
  },
  "rates": [{"ts_ms": 0, "rate": "0.0001"}]
}
```

## How a bar runs

The closed bar's signal decides what happens at the next trade open. Each
bar then runs in time order, and the open uses only what is known at the
open.

1. **Carry.** At a carry time, a position held since before it settles
   quantity × opening mark × rate against its collateral. Positive funding
   moves from long to short, and negative funding the other way. The short
   always pays borrow interest. A position opened at a carry time takes no
   part in it. One closed at a carry time settles it first.
2. **Liquidation at the open.** An opening mark that puts the collateral
   at or below maintenance, quantity × mark × maintenance rate, liquidates
   the position at that mark, reason `liquidation`.
3. **Stop at the open.** Otherwise a trade open at or past the stop closes
   the position there, reason `stop`.
4. **Exit signal.** Otherwise an exit signal closes it at the trade open,
   reason `signal_exit`.
5. **Entry signal.** A flat strategy opens at the trade open, unless the
   bar is `frozen`, the cap pays for less than one lot (`below_lot`), or
   the opening mark would put the new position at or below maintenance
   (`below_maintenance`). Nothing opens on a bar that closed a position.
6. **During the bar.** A mark extreme at or past the liquidation price
   liquidates the position at that price, reason `liquidation`. Otherwise
   a trade extreme at or past the stop closes it at the stop, reason
   `stop`. This includes a position opened at this open. Marks and trades
   are separate series, so a bar that reaches both cannot say which came
   first. It liquidates.

An entry spends at most `risk.max_account_pct` of the cash on margin and
fee. It takes the most whole lots whose exact margin, the notional
divided by the leverage, and whose fee fit within that. It posts that
margin rounded up to 12 decimals, or the cap less the fee when rounding
up would pass the cap. The stop sits the pack's percentage from the entry
price, rounded to 12 decimals away from it.

The liquidation price is the mark at which the collateral equals
maintenance. For a long it is (quantity × entry − collateral) ÷
(quantity × (1 − maintenance rate)). For a short it is (quantity × entry +
collateral) ÷ (quantity × (1 + maintenance rate)). It rounds to 12
decimals against the position, down for a long and up for a short, and
moves with carry. A long whose collateral covers its whole notional, such
as one at 1× that has paid no carry, has none.

A close values the collateral at the fill price, charges the fee on the
notional there and returns the rest to cash. A liquidation also charges
the liquidation fee. A stop, an exit and a liquidation follow one rule:
fees never take more than the collateral holds at the fill price. When the
fees due are more, the close charges all that is left and returns nothing.
When the price has gone past the whole collateral, the close charges no
fee, cash gains nothing and the loss beyond the collateral is added to
`uncovered`. Isolated collateral never draws on the cash held apart from
it. A liquidated strategy can enter again on a later entry signal. The
last bar's close values the position. Its signal is never traded.

## Read the result

Each `fills` row names the zero-based bar, the side, quantity, price, fee
charged, reason (`entry`, `signal_exit`, `stop` or `liquidation`) and the
cash after it. `collateral` is the margin an entry posted, or the
collateral a close valued at its price before fees. `cash_change` is what
the fill took from or returned to cash, and `uncovered` is the loss beyond
the collateral it left. A stop, exit or liquidation whose collateral
cannot cover its fees charges all of it and returns `0`, so its `fee` is
less than the fee due: `qty` × `price` × `fee_bps` ÷ 10,000, plus `qty` ×
`price` × `liquidation_fee_bps` ÷ 10,000 for a liquidation. Each `carry`
row gives the bar, rate, opening mark and change in collateral. Each
`decisions` row, from bar 1, gives the signal and the bar's outcome:
`warmup`, `flat`, `exit` (an exit signal while flat), `entry`, `hold`,
`frozen`, `below_lot`, `below_maintenance`, `signal_exit`, `stop` or
`liquidation`. A bar that opened a position and closed it during the bar
reads `stop` or `liquidation`, and its fills show both. At the close it
gives the cash, the collateral at the closing mark, the maintenance
margin, the equity (cash and that collateral), the signed quantity,
negative for a short, and the stop and liquidation price, or null.

The ledger gives `starting_cash`, `quote`, `product`, `side`, `leverage`,
`cash`, `equity`, `collateral`, `signed_quantity`, `entry_price`, `stop`,
`liquidation_price`, `net_carry` (carry received less carry paid),
`liquidations` (how many) and `uncovered` (every shortfall added
together). Cash rebuilt from `starting_cash` and each fill's `cash_change`
equals the ledger exactly. `model` declares these rules as
`isolated_mark`, version 1. `sha256` separates the plan, the recording,
the ordered decisions, fills and carry, and the ledger.

The ledger never rounds. A replay whose amounts need more than 60
significant digits stops with an error. A replay that would record more
than 100,000 fills stops with an error. Every refusal is a `ValueError`
with one fixed message that never repeats the input.

## What the replay leaves out

- One position in one market at a time: no adding to it, partial closes
  or hedging.
- Fills happen at the recorded trade open, the stop, the liquidation price
  or the opening mark, without slippage. Available size is unknown. Venue
  minimum sizes and price ticks are not applied.
- One maintenance rate stands for the venue's tiers. A venue that counts
  the closing fee in maintenance, or adds the opening loss against the
  mark to the initial margin, liquidates sooner or asks for more margin.
- A liquidation closes the whole position at once and returns what is
  left after fees, unless the liquidation fee takes it all. A venue that
  draws on an insurance fund or reduces positions automatically gives
  other results.
- Stops follow trade prices, as in the grid and basket replays. A venue
  stop that triggers on the mark gives other results. A bar that reaches
  both the stop and the liquidation price liquidates, even when the stop
  was probably reached first.
- Carry settles only at scheduled bar opens, on one constant calendar and
  the opening mark. A borrow pays no opening charge.
- Leverage is notional over posted margin. A venue that states spot margin
  leverage as total assets over collateral lets 10× borrow nine times the
  collateral, which is 9 here.

Results describe your recordings under these rules. They are not market
performance. The simulation starts from the recording's cash. It saves
nothing, never arms a run and never reads or writes a paper wallet. To
carry a validated margin plan forward on paper one closed bar at a time,
see [Forward paper accounts](forward-paper.md).

## Replay in the workstation

In **Strategies**, paste the 1.1 margin plan into **Raw JSON** under
**Technical JSON, import and export**, then save and validate it. **Margin
replay** appears under **Run this strategy** once the saved revision is
validated and has no unsaved edits. Choose a local JSON recording of at
most 1 MiB or paste it, then select **Replay margin plan**. A larger
recording is refused. A mebibyte holds at most about 6,700 bars of trades
and marks, and fewer with longer numbers or many carry rates. The largest
answer measured, two fills on every bar, was about 5 MB and took about half
a second. Each indicator adds work for every bar, so more indicators take
longer: ten 599-bar indicators took up to about three seconds, and fifty
took about 20 seconds.

The panel says what it cannot know: the contract terms, marks and funding
or borrow rates are used exactly as you entered them, the collateral is
isolated from the rest of your cash, available size is unknown, and the
result is a simulation on your recording, not market performance or a
forecast.

The result says how many fills were simulated, how many times the position
was liquidated and any uncovered loss. **Position at the last close**
comes first: the product, side and leverage, then the quantity, entry
price, stop and liquidation price. Right after it, a liquidation shows in
bold, such as **Liquidated once**, and so does any uncovered loss: the
loss beyond the isolated collateral, shown apart from cash and never taken
from it. Without a liquidation, that line reads "No liquidation" in plain
text. Then come the starting cash, cash, collateral, maintenance margin
and equity, and the net funding received or paid, or the borrow interest
paid. Each funding or interest payment shows its bar, rate, opening mark
and the amount received or paid. Each bar from bar 1 shows its signal and
outcome: **Warm-up**, **Flat signal**, **Exit signal**, or an **Entry
signal** that **Opened**, **Held**, was **Frozen: the entry was refused**
or **Refused** because the cap pays for less than one lot or the opening
mark would put it at or below maintenance. A bar that closed the position
reads **Closed on the exit signal**, **Stopped** or **Liquidated**. While
a position is open, each bar also shows its collateral, maintenance and
liquidation price at the close, then the cash and equity. Payments, bars
and fills are listed 25 at a time, with bars counted from zero as in the
downloaded result. Every number is the engine's exact decimal text. Expand
**How this replay fills, pays and liquidates** to read the model's rules,
and **SHA-256 digests** to check which plan and recording produced the
result. Download it to keep a copy. The digests are computed as the
[grid replay's](grid-replay.md#replay-in-the-workstation) are.

A result is shown only once its revision and plan digest are the saved
revision's, its recording digest matches the recording sent, and its
decision and cash digests match the bars, fills, payments and ledger shown.
The screen also checks it against the saved plan: the model must be
`isolated_mark` with the engine's words and the plan's timeframe, and the
product, side and leverage must be the plan's. A browser without SHA-256
shows none. Editing the plan or the recording clears the result, and an
answer for an earlier recording or revision is never shown.

The replay reads the saved revision only while the SHA-256 of its canonical
JSON still equals its id, and it checks the plan again as validation does.
It saves nothing, never arms a run and never reads or writes a paper
wallet.

The local route is
`POST /api/v1/strategies/drafts/{revision_id}/margin-replay` with the
recording as its `application/json` body. A revision that does not exist
answers 404 `draft_not_found`. One that is not a validated margin plan,
fails validation now or whose canonical JSON changed answers 409
`margin_not_validated`. A saved revision that cannot be read answers 500
`margin_revision_unreadable`. Query parameters or another content type
answer 400 `invalid_request`, and a body over 1 MiB answers 413
`recording_too_large`. A recording the replay refuses, a body that repeats
a key or one that is not JSON answers 400 `invalid_margin_recording` with
one fixed message. That includes contract terms that do not match the plan
and the recording. No refusal repeats the recording or a file path.
