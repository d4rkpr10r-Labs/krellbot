# ADR 0707 · Optional spot depth consumption in arrival order

## Context and options

Repeated simulations on a fresh snapshot can each consume the same units.
A public level 2 snapshot cannot establish a passive order's actual place
in line. Model a stated sequence of competing taker orders instead.

## Decision

Leave the single-order simulation unchanged by default. With FIFO takers
v1 enabled, first subtract one optional competing market order on the
same side. Then process one to sixteen identical user orders in arrival
order, each seeing the previous residual book. Fees and the estimated
quote change count only the user's fills. The estimate changes no
account, balance, run or order. Bind the assumptions and ordered
results to the receipt.

Sum the orders in the same fixed Decimal context as each walk, never the
caller's. Earlier orders can take every recorded level, so judge size
left unfilled against the snapshot's own last level, as one order would
be. The user orders together then match one order for their combined
size after the competing order, level for level.

## Consequences and reversal

There is no replenishment inside the scenario. A new scenario starts with
the original immutable book. This tests size reuse without assuming trade
or cancellation data. Remove the opt-in queue input to revert to the
single-order model.
