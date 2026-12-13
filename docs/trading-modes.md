# Trading-mode packs

Start with the action you need. The three Studio examples are ordinary
v1 spot packs. Their saved mode names and parameters describe teaching
examples. Orders use the entry, exit and risk instructions.

| Goal | What to validate in Strategies | Where it runs |
| --- | --- | --- |
| Buy once while flat | Original v1 rules | Run or a historical backtest |
| Recurring buys | 1.1 `execution.budget_schedule` and entry weights | Scheduled paper in Run |
| Scaled profit sales | A recurring plan with `take_profits` | Scheduled paper in Run |
| Trailing stop | A recurring plan with `trailing_stop_bps` | Scheduled paper in Run |
| [Grid](grid-replay.md) | 1.1 limits with `execution.grid` | Strategies · forward paper or replay |
| [Basket rebalance](basket-replay.md) | 1.1 targets and `execution.basket` | Strategies · forward paper or replay |
| [Short or perpetual](margin-replay.md) | 1.1 `execution.margin`, terms, marks and rates | Strategies · forward paper or replay |

For a continuing balance choose [Forward paper account](forward-paper.md).
Submit each closed observation manually. Keep doing so during a freeze so protective
exits can fill. Under Run → Spot order books, [forward quotes](forward-paper.md#maker-accounts)
use a separate account and the newest recorded book for the selected pair.

A valid document may support inspection only. Read the saved revision's
execution summary after validation. Replay needs a recording and starts
no scheduler. Budget, ladder and exit changes require a new validation.
See [Pack format](pack-format.md).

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
Each buy adds to one protected position. A lower price cannot lower its stop.

See **Operations → Journal** for each installment or skip. Missed intervals,
paused or frozen entries, insufficient cash, minimums and false signals
never queue delayed buys. The next tick records how many scheduled slots
were missed. A restart keeps the budget. A new arm starts a new schedule.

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
a partial sale until flat. One stop covers all remaining units. The 2% trail
starts at the entry close and follows later observed highs. It takes effect
after that bar. A pack exit or a triggered stop can sell sooner.

**Operations → Journal** shows the amount sold and the remaining quantity.
The installment receipt records the skipped buy and the target numbers sold.
A mismatched stop identifier, side or quantity holds scheduled changes until
protection can be verified.
A newly armed position with no recorded average cost waits for an ordinary
exit or manual close before using profit targets.

#### Limits and time exits

For a scheduled buy with a ceiling of 10 quote units per coin, use this
execution object.

```json
"execution": {
  "entries": [{"order_type": "limit", "limit_price": "10", "time_in_force": "gtd", "timeout_bars": 2, "weight_bps": 10000}],
  "limit_model": "close_confirmed_v1",
  "time_exit_bars": 6,
  "budget_schedule": {"every_bars": 5, "installment_quote": "25", "cap_quote": "100"}
}
```

An eligible signal starts one waiting instruction. The signal bar and the
next two bars may fill it. Both the modeled closed price and the execution
quote must fit under the ceiling after slippage. Fees count toward the 25
unit budget. A low between closes cannot trigger a fill. Executable
quantity is unknown from bars alone. Sizing uses available cash at the
fill. No cash is reserved while waiting.

Choose `gtc` to wait without a deadline. Choose `ioc` or `fok` to try only
on the signal bar. This model fills the whole calculated quantity or
cancels. A flat signal can still fill an existing instruction. An exit,
stop, pause or freeze cancels waiting buys when observed. Expired orders
never catch up. The journal shows placement time, expiry and outcome.

The optional holding limit applies to market orders too. Six bars after
the first buy, the next observed closed bar exits any remaining units.
Buying again does not reset the clock. Stops and ordinary exits can sell
earlier. A freeze still permits the sale.

### Grid (`kind: "grid"`)

For a multi-order ladder with level P&L, add [grid instructions](grid-replay.md)
to a 1.1 plan and choose forward paper or replay. The v1 mode below describes
a single position.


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

For target-weight orders on one wallet, add [basket instructions](basket-replay.md)
to a 1.1 plan and choose forward paper or replay.

Requires:

- `mode.targets`: 1–8 `{ "symbol": "...", "weight_pct": N }` rows
- `mode.threshold_pct`: drift band (exclusive of 0, ≤ 100)

Target weights must sum to 100 (±0.01). The pack validator checks thresholds and targets. The built-in moving average switch trades one pair. Target-weight orders require the separate basket execution plan.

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
