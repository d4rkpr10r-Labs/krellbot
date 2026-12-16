# 1119 Explain the budget when keeping a position

## Context
A strategy revision can name a higher limit without making more money
available for the paper position it takes over. A completed partial sale
can prevent any further purchases for that position.

## Options and decision
Do not infer current exposure from the market name or from draft bytes.
Show the difference between starting flat and continuing a position in
the order-size row. A disclosure before Start explains how the first fill,
average price, completed sales and pending bids affect the next action.
Keep unverifiable inputs unavailable. The recorded tick supplies the
actual values after the position is verified.

## Consequences and reversal
This adds no account lookup, execution action or new financial state.
If the handoff rules change, version the terms with their execution model
and update the review alongside the engine. See [ADR 0626](0626-managed-schedule.md).
