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

In the first-run wizard, Workspace starter chooser or Strategies under Free Starter Examples, expand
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

## Check a running strategy before pausing buys

After starting your own paper run, open **Run**. A list can show **On**
while the workstation is still confirming the selected market. **Pause new
buys** stays disabled until a status reply confirms this paper run can
take the action. If the status check fails, check the run again before
acting. Viewing a pinned example cannot pause a strategy.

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

## Review the example before starting your own run

On a spot starter card, **Explore a pinned run** keeps the example on
Kraken SUI/USD. Changing **Example allocation** affects only that example.
After choosing a strategy, check **Before this paper run** and the costs
above **Start paper run**. They describe the selected market and saved
strategy. For example, choosing Coinbase BTC/USD does not change the
Kraken example or copy its trial allocation into your account.

In **Markets**, open an eligible event contract and choose **Paper trade
this market**. Expand **Try the pinned Kalshi example** or **Try the
pinned Polymarket example** above the setup fields. This is a separate
synthetic market with its own 90% YES forecast. Neither replay step starts
a run or supplies your estimate. At the example price, five YES contracts
cost 2.50 plus fees. Settlement at zero would lose 2.5875 USD on Kalshi
or 2.5625 pUSD on Polymarket.

Close the example and review your own forecast or pack. Check the contract,
minimum edge, size, limits and blocking conditions before choosing Start.
Obtaining a current public book is separate from the offline replay.
After **Check market now**, a complete fill shows the estimated advantage
after fees at decision time and which side a later book could fill. A
missing or inconsistent receipt leaves that explanation unknown. Open
**Paper order receipts** for the actual simulated amounts.
