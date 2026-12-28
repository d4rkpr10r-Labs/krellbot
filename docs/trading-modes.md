# Trading-mode packs

Built-in trading modes (DCA, grid, rebalance) are **ordinary schema_version 1
DSL packs** plus a small optional `mode` object. They reuse validate-before-arm,
Research pins, receipts, and paper — not a parallel engine. Modes do not invent
live market performance; Research/fixture results stay labelled as backtest or
pinned data.

See also: [Pack format](pack-format.md).

## Where each behaviour runs

| Behaviour | What to validate in Strategies | Where it runs |
| --- | --- | --- |
| One buy while flat, held until the exit or stop | A v1 pack, such as a built-in example | Run, or a backtest in Research |
| Recurring buys | A 1.1 plan with `execution.budget_schedule` and market `entries` | Scheduled paper in Run |
| Weighted entries, profit sales or a trailing stop | The same plan with several `entries`, `take_profits` or `trailing_stop_bps` | Scheduled paper in Run |
| Limit buys or a time exit | The same plan with limit entries and `limit_model`, or `time_exit_bars` | Scheduled paper in Run |
| Grid ladder | A 1.1 plan with `execution.grid` | [Grid replay](grid-replay.md) or a [forward paper account](forward-paper.md) in Strategies |
| Basket rebalance | A 1.1 plan with `execution.basket` | [Basket replay](basket-replay.md) or a [forward paper account](forward-paper.md) in Strategies |
| Isolated short or perpetual | A 1.1 plan with `execution.margin` | [Margin replay](margin-replay.md) or a [forward paper account](forward-paper.md) in Strategies |

Run cannot open a grid, basket or margin plan, and Research backtests no 1.1 plan. A
replay runs one recording from start to finish. It starts from the recording's
cash, places no paper orders and keeps nothing. A forward
paper account keeps its own simulated cash and moves only when you send it the
next closed bar. Nothing steps it for you, even while it closes: after `CLOSE`,
keep sending bars until it reads closed. Two-sided market-maker quotes have the
same two choices under **Spot order books** in Run's advanced view:
[Replay two-sided quotes](maker-replay.md) on recorded books, or a
[maker account](forward-paper.md#maker-accounts) that reads one recorded book
each time you choose **Step on the newest book**. Scheduled plans are separate:
they run in Run on the venue's shared paper wallet. A 1.1 plan
that validates but fits no row, such as a scheduled limit without
`limit_model`, is inspection only: Strategies says so after validation, and Run
cannot open it. Before Run, Strategies lists a scheduled plan's cadence,
installment, cap, entry weights, profit targets and trail. A due buy is placed
only while the entry rule holds, and the cap applies to each start or applied
revision. A stored label never changes what runs, and a v1 pack's `mode` object
is metadata only.

## Start from a plan example

**Strategies → Plan examples** holds a 1.1 plan for each row above but the
first: recurring buys, scaled buys and sales, a timed limit buy, a grid on
candles, a grid on an order book, a basket, a borrowed short, and a long and
a short perpetual. Choose one to read what it does, what it needs, its
spending cap and where it runs now. **Open … as a draft** puts a copy in the
editor as a new, unsaved draft, the way a starter does. It makes no request
and saves, validates and arms nothing. Over unsaved work it asks first. Save
creates a new revision, and the revision that was open stays in the Library.
Validate it, then open it in Run (the three scheduled plans), or under
**Run this strategy** replay it on a recording you supply or start a forward
paper account (the other six).

These are not the three starter examples, which stay as they are. In every
plan example the entry rule holds once two closes exist and the exit rule
never does, so each one trades whenever its plan allows. They show how the
orders work. They are not signals or advice, and their prices are
illustrative. A [test](../tests/test_plan_examples_run_where_they_say.py)
runs each where this table says: the scheduled plans through the offline
paper tick and the others through their replay route, not as forward paper
accounts, on made-up data.
Under each one, **Compare two example runs** shows two saved simulations
that differ in one setting ([offline examples](offline-examples.md#plan-example-runs)).

## Names in Studio

Studio names each example for the rule it runs. The original labels remain in the
pack files so previously saved revisions and receipts keep their identities.

| Studio example | Stored label | What happens |
| --- | --- | --- |
| Buy and hold with a stop | DCA | Buys while flat and holds until stopped. No recurring adds. |
| Range entry and exit | Grid | Buys at the low band and exits at the high band or stop. No order ladder. |
| Moving average switch | Rebalance | Trades a single pair above and below its moving average. No basket allocation. |

## Reserved mode ids

| Mode       | Pack `id`         | `mode.kind`  | Default label   |
|------------|-------------------|--------------|-----------------|
| DCA        | `mode-dca`        | `dca`        | DCA             |
| Grid       | `mode-grid`       | `grid`       | Grid            |
| Rebalance  | `mode-rebalance`  | `rebalance`  | Rebalance       |

A pack that uses one of these ids **must** include a matching `mode` object.
Ordinary user packs must not claim these ids.

## Required DSL fields (every mode)

Same as any schema_version 1 pack: `schema_version`, `id`, `version`, `label`,
`author`, `timeframe`, `indicators`, `entry`, `exit`, `risk`, `markets`.

- `origin` is **required** for mode packs (built-in provenance string).
- Long-only DSL constraints stay in force (no short / leverage / futures).
- Interval and bar cadence use `timeframe` (`1h` / `4h` / `1d`). There is no
  hidden CLI scheduler product for modes.
- Position sizing uses `risk.max_account_pct` (and the pack stop). The
  engine buys only while flat, sized at that percent of equity, and never
  adds to an open position.

## Optional `mode` metadata (additive)

`mode` is optional on ordinary packs. When present, schema_version stays `1`
and packs without `mode` remain valid.

### DCA (`kind: "dca"`)

No extra `mode` keys. `timeframe` sets the decision cadence: one
closed-candle decision per bar. Evaluation is still last-bar long/flat, so
the engine places one buy while flat, sized at `risk.max_account_pct` of
equity, and holds it. It does not buy again each interval. It buys again only
after the exit or the stop leaves it flat. The built-in pack's exit
(`close <= 0`) never fires, so its 15% stop is what closes the position.

```json
"mode": { "kind": "dca" }
```

### Recurring paper buys in 1.1

To buy more than once while holding, edit a spot pack in **Technical JSON**.
Set numeric `schema_version` to `1.1` and add the following top-level field.

```json
"execution": {
  "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
  "budget_schedule": {"every_bars": 2, "installment_quote": "25", "cap_quote": "60"}
}
```

Save and validate, then open in Run. A closed bar sets the schedule when
first observed. With an eligible entry every two bars, this example allocates
25, 25 and 10 quote units. The original account cap can reduce this total.
The wallet charges the actual fill plus fees, keeping rounding dust in cash.
Each buy adds to one position, and one stop covers it. The stop starts at the
pack's stop rule applied to the close of the bar that buys. It rises to the
same rule at each later close where a buy fills or the entry rule holds, also
after the cap is reached, and never moves down.

See **Operations → Journal** for each installment or skip. Missed intervals,
paused or frozen entries, insufficient cash, minimums and false signals
never queue delayed buys. The next tick records how many scheduled slots
were missed. A restart keeps the budget.

Applying a revision, or stopping and starting the run, makes a new arm with
a new schedule and budget. A new arm starts its budget only from a flat
position. While the run still holds anything bought before the new arm, by
earlier installments or by a v1 run of the same strategy, the plan buys
nothing, as a v1 run does, and the journal shows each due bar as skipped
(holding). Its exits and stop still work. Once the exit or the stop sells
that position, the next due bar buys from the new budget. Close position
sells it too, but then holds new buys until you resume them.

#### Weighted entries and profit sales

For a scaled position, use this execution plan with your existing entry,
exit and risk rules.

```json
"execution": {
  "entries": [
    {"order_type": "market", "time_in_force": "ioc", "weight_bps": 4000},
    {"order_type": "market", "time_in_force": "fok", "weight_bps": 6000}
  ],
  "budget_schedule": {"every_bars": 2, "installment_quote": "100", "cap_quote": "100"},
  "take_profits": [
    {"gain_bps": 500, "weight_bps": 3000},
    {"gain_bps": 1000, "weight_bps": 7000}
  ],
  "trailing_stop_bps": 200
}
```

An eligible buy uses 40 quote units. Two bars later the next eligible buy
uses 60. A skip leaves the same weight for the next scheduled slot. A higher
cap lets the cycle repeat. An exit does not replenish the cap.

Profit sales are checked every observed closed bar. A modeled price at least
5% above the average buy fill sells 30% of the position. At 10%, the engine
sells the rest. Fees still apply. A jump over both targets sells once. Small
sales wait if they would leave less than the venue minimum. No buys follow
a partial sale until flat. One stop covers all remaining units. It rises to
the pack's stop or the trail, whichever is higher, on the bar of a sale too,
and never moves down. The 2% trail starts at the entry close and follows later
observed highs, also while indicators warm up. It takes effect after that bar.
A bar whose exit is held raises no stop, but the trail still counts its high.
A due buy waits while the trail is at or above the close. A pack exit or a
triggered stop can sell sooner. A sale is decided at the price the paper
wallet would fill at. The wallet checks its price again as it sells. If the
price has fallen below the target by then, it refuses the sale: nothing is
sold, the journal shows `refused: profit_price_not_met` with an Operations
alert, and the next bar decides again.

**Operations → Journal** shows the amount sold and the remaining quantity.
The installment receipt records the skipped buy and the target numbers sold.
A mismatched stop identifier, side or quantity holds scheduled changes until
protection can be verified. Each such bar is journaled as
`refused: protection_mismatch` and raises an Operations alert. The pack's exit
and the stop still sell. The trail keeps following the highs, and the stop
rises to it once protection is verified.
A run started again over its position has no recorded buy price. Until that
position is sold it makes no profit sale, but its trail follows the highs from
its first bar.
Krellbot never rewrites a running plan's file. If the file changes anyway and
the run's progress no longer fits it, such as fewer entries or targets than the
run has used, or a new timeframe whose bars do not line up with the run's start,
the run holds its buys and profit sales and journals
`installment skipped (plan changed)`. Its exit, stop and trail keep working.
Once the position is sold, it buys from the first entry again. After a new
timeframe, start the run again.

#### Limits and time exits

To run a scheduled limit buy, name its fill model. For a buy at 10 quote
units per coin or less, use this execution plan.

```json
"execution": {
  "entries": [{"order_type": "limit", "limit_price": "10", "time_in_force": "gtd", "timeout_bars": 2, "weight_bps": 10000}],
  "limit_model": "close_confirmed_v1",
  "time_exit_bars": 6,
  "budget_schedule": {"every_bars": 5, "installment_quote": "25", "cap_quote": "100"}
}
```

A due bar with an eligible entry places one waiting limit at 10 with the
25-unit budget. That bar and the next two can fill it. It buys on the first
closed bar whose close and whose paper buy price after slippage are both at
or under 10. A low under 10 with a close above it never fills. The paper
wallet checks its price again as it buys and refuses a price above the
limit. Fees count toward the budget. No cash is reserved while the limit
waits. When it fills, it buys what the 25-unit budget buys at that bar's
close, as a market buy would. The wallet must hold the whole budget on the
bar that places the limit, on each bar it waits and on the bar it fills.
With less, the limit is cancelled as `insufficient cash`, never filled
smaller. A flat signal does not cancel a waiting limit, and a due bar while
it waits places no second one.

Choose `gtc` to wait without a deadline. Choose `ioc` or `fok` to try only
on the bar that places it. Either fills the whole quantity or nothing. The
deadline counts bars from the bar that placed the limit, by the bars'
timestamps, not the clock. A missed tick or a gap in the candles never
extends it. The last eligible bar can still fill it. If it does not, or if
the first bar a tick sees is already past the deadline, the journal shows
`installment skipped (limit expired)`. A missed bar is never bought late.

A waiting limit is cancelled, and never fills later, by a pack exit, a stop,
a take-profit sale on that bar (whether or not it sells), a refused buy, or
anything that would stop a market buy placed on that bar. That includes a
pause, a freeze, a paper or daily loss limit, the license, a protection or
reconciliation hold, a stop the run cannot verify, the plan's own holds
(such as scaling out or a stop at or above the close), an open order the
venue could not read, the plan's cap, market rules that cannot be used, too
little cash, and a budget under the pair's minimums at that bar's close.
The same checks keep a due bar from placing a limit. A stop, pause or
freeze saved while a tick runs, before it records the limit as waiting,
cancels it too. So do a freeze or a pause that was engaged and released
between two ticks, a changed plan file, a new arm (an applied revision, or
a stop and a start), and a journaled limit that is not the one the plan
places (`limit mismatch`). A bar recorded without the plan, such as under a
Krellbot version that cannot run it, drops the limit. A missed tick, which
records nothing, does not. **Operations → Journal** shows
`waiting for limit 10`, then the buy or the skip with its reason, such as
`limit expired`, `freeze changed`, `pause changed`, `plan changed` or
`scaling out`.

`time_exit_bars` works with market entries too. Six bars after the first
buy, the first closed bar observed sells every unit the strategy holds by
its own records. Like any exit, it leaves coins held outside the strategy
alone, except after a sale whose record was lost while the wallet held the
same coin from outside: the strategy then counts that coin as its own.
Buying again, a partial profit sale or a restart does not reset the clock.
A pause, a freeze or a loss limit does not hold the sale. If a bar's exit
is held, the next bar sells. A stop or the pack's exit can sell earlier,
and nothing is sold twice. A run started over a position an earlier run
bought cannot date that position, so it never sells it on time. Its stop
and exit still sell it, and like any scheduled plan it buys nothing until
that position is sold (`holding`). If the run's own records lose a
position's first buy, its due buys are skipped as `holding age unknown`,
unless another hold, such as a freeze, names the bar.

A buy by a limit and a sale by the holding time keep the pack's own signal
in the run's record, so Run never shows them as a buy or sell signal.

### Grid (`kind: "grid"`)

A 1.1 plan can describe a multi-order ladder with P&L per level. See
[Grid replay](grid-replay.md). **Strategies** can replay it on a recording or
run it in a [forward paper account](forward-paper.md).

Requires `mode.levels` (integer 2–50): how many long-only grid steps the pack
describes. Band edges and triggers stay in `indicators` + `entry` / `exit`
(typically `highest` / `lowest` or SMAs). This is **not** a full exchange grid
bot: no short legs, no venue-native grid API, no hidden multi-order ladder
outside the long-only DSL decision.

```json
"mode": { "kind": "grid", "levels": 5 }
```

Built-in pack: `src/krellbot/packs/modes/mode-grid.json` (package resource
`krellbot.packs.modes`). It is an ordinary schema_version 1 pack: last-bar
long/flat with `highest` / `lowest` band edges, `mode.levels` as declarative
metadata, and `risk.max_account_pct` for sizing. Honest limits versus a full
exchange grid bot stay as above — long-only DSL until shorting is independently
qualified; `levels` does not invent resting ladder orders on the venue.

### Rebalance (`kind: "rebalance"`)

A 1.1 plan can describe a target-weight basket that shares one cash balance
across its markets. See [Basket replay](basket-replay.md). Strategies runs it
in that replay or in a [forward paper account](forward-paper.md), and its
targets must total exactly 100.

Requires:

- `mode.targets`: 1–8 `{ "symbol": "...", "weight_pct": N }` rows
- `mode.threshold_pct`: drift band (exclusive of 0, ≤ 100)

Target weights must sum to 100 (±0.01). The pack validator checks thresholds and targets, but a v1 pack
never trades them. The built-in example buys and sells one pair on its moving average, and strategy-owned
versus external inventory separation is unchanged. Only a 1.1 basket plan acts on the targets.

```json
"mode": {
  "kind": "rebalance",
  "threshold_pct": 5,
  "targets": [
    { "symbol": "BTC", "weight_pct": 60 },
    { "symbol": "USD", "weight_pct": 40 }
  ]
}
```

## Validation

`krellbot.pack.lint.check` validates structure (including `mode` when present).
Mode contract rules (id ↔ kind, required `origin`, rebalance weight sum, and
reserved-id without `mode`) live in `krellbot.pack.modes` and run as part of
lint. A mode pack missing required fields is refused.

## Built-in files

Shipped mode packs live under `src/krellbot/packs/modes/` as
`mode-<kind>.json` and load through `krellbot.packs.mode_packs` (package
data only; no hidden CLI scheduler). `GET /api/v1/packs/starters` lists
them under the additive `modes` array (same row shape as `examples`).
DCA paper-arms on the Kraken wave pair `XXBTZUSD` behind fakes.

## Research pins

Mode packs run through the existing Research path against pinned fixture
CSV (`tests/fixtures/candles/mode_research_pin_1h.csv` /
`mode_research_pin_1d.csv`). Receipt detail sets `data_source: pinned_csv`
when offline CSV is used. UI copy labels results as backtest / pinned
fixture — not live market performance.

## Honesty

- Mode packs are presets / teaching shapes, not performance claims.
- Grid is long-only DSL until shorting is independently qualified.
- The built-in grid pack is **not** a full exchange grid bot (no short /
  leverage / futures grids, no venue-native grid API, no hidden multi-order
  ladder beyond the long-only DSL decision).
- Do not present mode Research or fixture metrics as live market performance.

## Paid launch family (DCA)

Paid 1.0 launches **one** pack family: the DCA mode pack family
(`paid-launch-dca`). Honesty rules (no returns promises; fixture/backtest
labeled; not personalized advice; catalogue `pack_sha256` matches installed
bytes) live in [launch-pack-family.md](launch-pack-family.md) and
`krellbot.packs.launch_family`.
