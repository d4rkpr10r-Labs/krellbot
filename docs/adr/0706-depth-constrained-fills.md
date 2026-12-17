# ADR 0706 · Price historical spot orders from observed depth

## Context and alternatives

A candle supplies no executable quantity. Filling a whole order at the
best quote also overstates available depth. Apply the depth-constrained
model to a selected local snapshot with independently checked levels.

## Decision

Assume funding or inventory for one hypothetical order. Walk opposite
levels in price order until the quantity, limit or book boundary. Charge
the venue's modeled taker fee at each level. Use Decimal throughout and
expose the cash and inventory changes, ordered legs, remainder and residual
depth. Market impact here is the observed price ladder. Do not add bar
slippage or invent more size. Hash the input book and the result.

## Consequences and reversal

No substitution for missing depth. Queue position and latency are unknown.
A structurally valid local recording cannot prove what would have filled.
The simulation uses no wallet and creates no open order. Removing this
control leaves the earlier price models and archive intact.
