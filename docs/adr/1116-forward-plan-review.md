# 1116. Use the saved execution plan in a forward account review

## Context

The workstation can open an isolated forward account for a v1.1 grid,
basket or margin strategy. Ordinary spot descriptions refer to a single
purchase and a stop below the signal close. Those descriptions contradict
a short position and obscure the sizing of a grid or shared basket.

## Decision

Use the same five fields in Strategies and at account setup. Resolve the
market, conditions and indicator periods from the revision. Check the
execution fields before using their values. The order and risk model must
agree. Return unknown if the review cannot establish those terms.

For a grid, show the starting cash cap and each corresponding buy, sell
and weight. Compare the stored decimal strings as scaled integers. A
depth-constrained order can use only the recorded liquidity. For a basket,
validate targets against the shared quote and distinguish the signal
market from the full allocation. For margin, name the product, direction,
isolated collateral, leverage and mark-based protection.

Use the reviewed allocation and loss evidence in the detailed explanation
for v1.1 plans. Keep single-order limitations and signal-bar stop wording
on their applicable v1 strategy. Forward fees and prices come from
operator data. Scheduled spot fee estimates would describe another model.

## Consequences

The review reads local bytes without starting an account or contacting
a provider. Manual observations, freezes, timing and loss controls still
govern new exposure. A stop cannot guarantee a realized loss amount.
Malformed or unsupported evidence stays unknown. The server remains the
authority for eligibility, pack validation and account state.

## Reversal

A replacement view should use the same saved terms and preserve all
six forward examples, including the distinct stop direction for shorts.
