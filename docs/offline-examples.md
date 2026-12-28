# Offline examples

## ETH stop example

On Workspace, choose **Try a stop example**. It works before the local
session connects and needs no key or internet connection. It never
leaves Workspace and changes no paper run, balance, order or setting.

The example uses the 24 synthetic hourly ETH-USD candles for Coinbase
behind the 24-bar comparison in
[Find where paper and replay diverged](paper-comparison.md). They are
made up: not market data, a forecast or a result. A breakout strategy
bought ETH during the rally. Bar 9 closed at 3601.79 USD and bar 10
opened at 3061.52 USD. Bars count from 0, as **Why different?** counts
them.

The example compares **Static v1** and **Ratcheted v1**, the rules that
**Rerun the other rule** compares, in the engine's own words for each
rule and for next-open fills. Each stop sits a multiple of the average
true range (ATR) below the close of an entry signal. Choose 1, 2, 4 or
7 × ATR to see the simulation saved for that distance. Choosing one
recalculates nothing. **Reset stop distance** returns to 2 × ATR, the
strategy's own. The screen shows at most 8 decimal places of a price;
hover over a price with a mouse to see its exact saved value.

| Distance | Static v1 | Ratcheted v1 |
| --- | --- | --- |
| 1, 2 or 4 × ATR | Holds through bar 10, sells on bar 11 at 2652.4031350 | Sells at bar 10's open less slippage, 3059.9892400 |
| 7 × ATR | Holds through bar 10, sells on bar 11 at 2652.4031350 | Holds through bar 10, sells on bar 11 at 2652.4031350 |

At 2 × ATR the ratcheted stop rests at 3403.11301269531268. Bar 10 opens
below it, so the stop sells at that open, less slippage. The static
stop, 2963.885000000000210, stays below bar 10's low of 3009.57. Bar
10's close meets the exit rule, but bar 11 opens at 2653.73, below the
stop, so the stop sells at that open, less slippage, instead of the
queued exit. A stop price is never a guaranteed fill. Each simulation
starts with 1,000 USD and pays the 1.20% Coinbase paper fee and 0.05%
slippage on each fill. Executable size is unknown. The example does not
pick a best distance.

The example's file loads only when you open it. If it cannot load, or
its contents no longer fit the example's sentences, the example says it
is unavailable and shows no numbers.

## Keep the example true

`tests/test_eth_stop_example_matches_the_engine.py` reruns both rules at
every distance through `stop_variant`, the call behind **Rerun the other
rule**, with a dataset stored in a temporary folder. It keeps only what
the example shows and fails when
`frontend/src/features/onboarding/ethStopExample.json` differs. It also
checks that the Krellbot home is untouched. After an intended engine
change, rewrite that file, then review the diff and the sentences above:

```sh
uv run python -m tests.test_eth_stop_example_matches_the_engine
```

## Starter example runs

In the first-run wizard, Workspace's starter chooser or Strategies under
**Free Starter Examples**, choose **See an example run** on a starter.
Every starter the catalogue ships has one: Dual moving average, Mean
reversion and Range breakout. Opening one makes no API request and
changes no strategy, paper run, balance, order or setting, nor the
market or starter you choose. In Strategies it leaves the draft you are
editing as it is and keeps its unsaved changes and cursor position:
only **Use** replaces the draft, as it always has. The first one you open loads its
code from the local app.

All three use the same 84 synthetic hourly SUI/USD candles for Kraken,
the starters' own market, whatever market you choose for your run. They
are not market data, a forecast or a result. They were made up so that
each starter makes one gain and one loss: the exit rule sells one trade
at a gain and a stop sells the other at a loss. The totals do not show
which starter is better. Bars count from 0.

The trade-off is buy size, the share of the balance each buy may spend,
fees included. Choose 5%, 10% or the starter's own share to see the
simulation saved for it. Choosing one recalculates nothing. The trades
fall on the same bars at every size: a bigger share gains more on the
trade that rises and loses more on the one that falls. **Reset buy
size** returns to the starter's own share. Each run ends with no SUI
and this cash, in USD after fees:

| Starter | 5% | 10% | Own share |
| --- | --- | --- | --- |
| Dual moving average | 999.77 | 999.44 | 997.83 at 25% |
| Mean reversion | 997.85 | 995.62 | 990.95 at 20% |
| Range breakout | 1,004.72 | 1,009.39 | 1,018.60 at 20% |

Bar 82 opens at 20.20, below the Dual moving average and Mean reversion
stops, so each sells at that open, less slippage: 20.1899000. The Range
breakout stop, 24.72411698893721075, sells on bar 80 at that price, less
slippage. A stop price is never a guaranteed fill. Each simulation
fills at the next bar's open, starts with 1,000 USD and pays the 0.40%
Kraken paper fee and 0.05% slippage on each fill. Executable size is
unknown. The example does not pick a best size.

The example's file loads only when you open one. In Workspace's chooser
and in Strategies a run shows only for the starter rules it used: the
browser compares a digest of the starter's pack with the one saved with
the run. If the file cannot load, its contents no longer fit the
example's sentences or the rules differ, the example says it is
unavailable and shows no numbers.

## Keep the starter examples true

`tests/test_starter_run_examples_match_the_engine.py` runs every starter
the catalogue lists at each buy size through the backtest engine and the
trade list Research shows, on synthetic candles it builds in code. It
keeps only what the example shows or checks and fails when
`frontend/src/features/onboarding/starterRuns.json` differs, so a
changed engine answer, a changed starter or a starter added without an
example fails there. After an intended change, rewrite that file, then
review the diff and the sentences above:

```sh
uv run python -m tests.test_starter_run_examples_match_the_engine
```

## Plan example runs

In Strategies, open **Plan examples**, choose an example and select
**Compare two example runs**. Two simulations saved from the engine
show what one setting changes: the amount per buy of the three
scheduled plans, the BTC weight of the basket, with USD taking up the
difference, or the account cap of the two grids and three margin
plans. Each pair runs on the same made-up hourly candles, not market
data, a forecast or a result to expect, and does not show which setting
is better. These examples are not starters.

Choose either value to see its first fill, the number of fills, the
fees paid, the ending cash and the open position. Ending cash leaves
out the open position, and a margin position's collateral, so both
show. A margin plan's collateral also moves with a made-up hourly rate
of borrow interest or funding. Choosing one recalculates nothing and
changes no draft, strategy, paper run, balance or order. **Open … as a
draft** opens the original plan, whichever run is shown. The runs and
their file load only when you first open them. If the file cannot be
read, the runs say they are unavailable and show no numbers.

## Keep the plan example runs true

`tests/test_plan_example_runs_match_the_engine.py` runs every plan
example twice on made-up prices it builds in code: as shipped and with
its one setting changed. The scheduled plans run close by close through
the offline paper tick, each in a temporary home with a simulated
wallet and made-up order rules. Their candle count and starting cash
are read back from the runs, and every fill's price and fee must match
the slippage and fee the screen states, after the engine rounds them
down. The others run through their replay engines. It keeps only what
the runs show, with a digest of each example's plan, and fails when
`frontend/src/features/strategies/planExampleRuns.json` differs. A
changed engine answer, a changed example or an example added without
runs fails there. After an intended change, rewrite that file, then
review the diff and the sentences above:

```sh
uv run python -m tests.test_plan_example_runs_match_the_engine
```
