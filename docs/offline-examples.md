# Offline examples

## Explore an ETH stop

On Workspace, select **Try an ETH stop example**. These saved simulations
use 24 synthetic hourly candles for ETH-USD on Coinbase and 1,000 simulated
USD. No key, network connection or paper account is needed. Looking at
another stop distance changes only this example.

At the original distance of two average true ranges, the rising stop
sells on bar 11. The static stop sells one bar later. The gap means the
simulated fill can be below the trigger. Select seven average true ranges
to see both rules hold through bar 11 and exit on bar 12. These are
illustrations on a single synthetic day. They do not select an optimal
distance or estimate the amount available to trade.

Open **Rules and evidence for this distance** for the strategy, costs,
pack, input, scenario, decision and ledger hashes. The comparison screen
uses zero-based indices 10 and 11 for the same two bars.

## Reproduce the evidence

Run `python -m pytest tests/test_guided_spot.py` in the frozen development
environment. It reproduces each trial with a private temporary dataset.
The source is the J10 ETH breakout fixture in tests/fixtures/candles.
For an intentional refresh, `python -m tests.test_guided_spot` rewrites
only the example JSON. Review changes to all eight receipts and confirm
the explanation still matches before accepting the update.

## Try the three starter strategies

In the first-run wizard or the Workspace starter chooser, expand
**Explore a pinned run** on any starter. All three use the same 49
synthetic hourly Kraken SUI/USD candles even if you plan to run on a
different market. Each example shows a buy signal, the next open fill,
a same-bar stop if one occurred, and the final value including open
positions.

Select 5%, 10% or the original allocation. This changes how much of
1,000 simulated USD the example can use for a buy. The original rules,
your saved settings and any active paper account remain unchanged. A
smaller order limits exposure on that trade. It cannot guarantee a
maximum loss.

The inputs extend the J11 moving-average crossover fixture with five
synthetic bars that include a high-volume rise and reversal. Run
`python -m pytest tests/test_pinned_starter_runs.py` to reproduce all
nine results and check catalogue coverage. Use
`python -m tests.test_pinned_starter_runs` for a deliberate refresh
and review each changed receipt.

## Replay a waiting decision on Kalshi or Polymarket

Start the local workstation. Choose **Run** and expand **Prediction
paper runs** even if you have no runs. Open **Why is the paper run
waiting?** and choose **Example venue**. These fixtures use the local
replay engine without a provider connection, credentials or a saved run.

**Replay the repeated book** keeps the decision pending. The second
check returned the original observation, so no money was spent.
**Replay a later book** finds a fresh quote with enough size two seconds
after the decision. The example fills five YES contracts at 0.50 each.
After fees the remaining balance is 97.4125 USD on Kalshi or 97.4375
pUSD on Polymarket. Settlement is still unknown.

Choose **Restart the example** and repeat the two steps to see the same
result. Changes in depth, price or fees can give different results on
other recordings.
