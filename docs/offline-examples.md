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
