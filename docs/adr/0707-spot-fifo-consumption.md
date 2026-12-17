# ADR 0707 · Optional spot depth consumption in arrival order

## Context and options

Repeated simulations on a fresh snapshot can each consume the same units.
A public level 2 snapshot cannot establish a passive order's actual place
in line. Model a stated sequence of competing taker orders instead.

## Decision

Leave the single-order simulation unchanged by default. With FIFO takers
v1 enabled, first subtract one optional competing market order on the
same side. Then process one to sixteen identical user orders in arrival
order, each seeing the previous residual book. Only user fills incur
costs in the simulated account. Bind the assumptions and ordered results
to the receipt.

## Consequences and reversal

There is no replenishment inside the scenario. A new scenario starts with
the original immutable book. This tests size reuse without assuming trade
or cancellation data. Remove the opt-in queue input to revert to the
single-order model.
