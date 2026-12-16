# 1015. Compare each shipped paper plan at two sizes

## Context

The paper plan chooser added nine shipped 1.1 examples. Copying an example
into a draft did not show the effect of changing an order size. A single-entry
backtest would miss the second buy or treat a margin contract like spot.

## Decision

Pin two synthetic trials for every bundled document. Change just the amount
per cycle, the account cap or the split between BTC and cash in the basket.
Keep the source pack and input recording fixed for the original. The smaller
trial has its own pack hash and uses the same recording. Scheduled examples
use the real offline paper tick with a private wallet. Other examples use
their own replay engines with separate balances.

Show the first fill, total fills, ending cash and supporting hashes. Keep the
selector local to the original example. Never attach its output to an edited
revision, change a draft, or promote these traces to evidence for a run.

## Consequences

Updating an example, engine projection or input requires reproducing the
corresponding pair. The test independently checks both projections and the
direction of the change. Additional trials add bundled data. The chooser
does no remote fetch or simulation and writes no account state.

## Reversal

Remove the chooser disclosure and its data. Existing drafts, engine records
and settings are independent of this feature.
