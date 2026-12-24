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

Compute in one fixed Decimal context of 72 digits, never the caller's.
Every amount and fee is then exact, and a result that would need rounding
is refused. Fees are not rounded. Say what left size unfilled. It is the
limit price when the last recorded level is at or beyond the limit, since
any deeper level is beyond it too. Otherwise it is the end of the recorded
levels, past which liquidity is unknown. Only a snapshot with a book can be
used.

## Consequences and reversal

No substitution for missing depth. Queue position and latency are unknown.
A structurally valid local recording cannot prove what would have filled.
The simulation uses no wallet and creates no open order. Removing this
control leaves the earlier price models and archive intact.
