# 0622 · Reconcile planned grid bids and open cost in the risk dashboard

## Context

Grid accounts reported all cash as available, omitted commitments to resting bids and included the entry commission in open cost. Other spot views exclude fees from open cost. Margin carrying charges can also make the posted balance negative while the marked position still meets maintenance.

## Decision

Project the quantity and limit of each outstanding grid bid with the declared trading fee. Subtract this amount from available cash. A close cancels planned bids. Recover remaining grid basis from the level's closing value and unrealized result, then remove its entry commission. Use cash and basis for the realized result after fees. Margin displays a signed collateral balance separately from marked value.

## Alternatives, consequences and reversal

Replaying the orders during every dashboard read would duplicate the executor. The local receipt has the quantities, prices, fees and outstanding orders already. Planned bids can still be blocked at the next check. The change affects projections only. Restore the prior projections without migrating accounts or changing any fill, receipt or decision.
