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
