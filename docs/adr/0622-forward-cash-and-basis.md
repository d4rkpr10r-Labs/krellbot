# 0622 · Reconcile planned grid bids and open cost in the risk dashboard

## Context

Grid accounts reported all cash as available, omitted commitments to resting bids and included the entry commission in open cost. Other spot views exclude fees from open cost. Margin carrying charges can also make the posted balance negative while the marked position still meets maintenance.

## Decision

Project the quantity and limit of each outstanding grid bid with the declared trading fee. Subtract this amount from available cash. A close cancels planned bids. Use the current exact held size and level's buy limit for grid basis without fees. Use cash and basis for the realized result after fees. Margin displays original posted margin and marked value. Also show signed collateral before the mark by adding the settled carry since the current entry to its posted margin. This optional field on new committed heads leaves old receipts readable and does not change marked valuation or the paper loss gate.

## Alternatives, consequences and reversal

Replaying the orders during every dashboard read would duplicate the executor. The local receipt has the quantities, prices, fees and outstanding orders already. Planned bids can still be blocked at the next check. The change affects projections only. Old heads remain readable and the extra balance appears on the next normal account write. No migration or change to fills or decisions is required.
