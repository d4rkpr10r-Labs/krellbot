# 1116 · Review a forward grid or basket plan beside it in Strategies

## Context

A forward paper account runs a validated grid or basket revision on bars
the owner sends ([ADR 1011](1011-forward-paper.md)). Main then started
these accounts through the API only, so the owner read the plan in
**Strategies** first. There, every grid and basket plan showed **Unknown**
in **Before this paper run**. The detail panel described them as single
orders: a percentage "per entry", a stop from "the signal bar's close"
that is raised later, "cannot go short, take partial exits", and the
scheduled market's hourly checks, venue fee and slippage. None of that is
what the grid or basket engine does.

## Decision

Read the saved revision in `frontend/src/features/paper/forwardSummary.ts`
and fill C-05a's five rows ([ADR 1133](1133-scheduled-plan-review.md))
with what `execution/grid.replay_grid`, `application/basket.replay_basket`
and `application/forward` do. A grid states its cash (its
`max_account_pct` of the starting cash), its levels and their shares of
that cash, the candle or depth fill rule, the stop set once below each
buy price that wins its purchase bar, and the exit rule selling every
level. A basket states its shared cash, targets as written
(a missing quote target is 0%), the drift band, its stops at the highest
price paid and the exit selling everything at the next open. A 100%
stop, or an average true range stop below zero, sits at zero and is
stated as never selling. Both state the fee, that repeated trades can
lose all the cash, and when an account bar may buy.

Both engines act on the bar before: a bar's buys, rebalances and exit
sales follow the decision on the previous closed bar. So a bar where an
indicator in the rules has no value (`pack/evaluate` calls it warm-up
and never reads the exit) can still trade, and only the bar after it
buys nothing and cannot start an exit sale; stops, targets and an exit
already queued on a depth grid still sell. Near its engine limits the
account closes itself: candle grids and baskets sell everything at the
next open, while a depth grid sells only into recorded bids and can keep
units for good, because no bar past the limit is taken.

Only exact plans are read: the schema's key sets and limits, prices
compared as exact decimals, weights summing to exactly 100 and asset
targets within the account cap. Basket pairs are read as
`research_portfolio.market_identity` reads them; a reading the mirror
cannot be sure of shows **Unknown**. The detail panel uses the review's
size and loss rows for these plans, drops the single-order notes and
hides the scheduled market's costs. Its single-order allocation and
stop rows are not shown for these plans, so the size and loss appear once.

`forwardPlanExamples.json` lists every sentence the examples' reviews
show, once, as a claim with an id; the frontend test checks that each
example's rows are exactly its claims, in order.
`tests/test_forward_plan_review_matches_the_engine.py` proves each claim
by id with the engines, or names the forward account test in
`tests/test_forward_grid.py`, `tests/test_forward_basket.py` or
`tests/test_forward_commit_clock.py` that pins it, and fails on any claim
it does not prove. Changing a sentence in the review alone breaks the
frontend test, and changing a number a claim states breaks the engine
test. The engine test does not read the rest of a claim's words, so an
edit to a claim must be checked against the test that proves its id.

## Consequences

The review never starts, validates or arms anything. The server still
refuses a market, recording or bar it cannot use. Margin plans keep
showing **Unknown**, although forward margin accounts now run on main:
this review has no reader for margin plans, so it states nothing about
them. Reading them takes one more reader in
`forwardSummary`, its examples in the fixture and its claims in the
engine test. A maker account ([ADR 1012](1012-forward-maker.md)) starts
from a market and its settings, not a saved revision, so this review
never shows one. The forward account screen sits in the editor, on the same
page as this review, so it does not repeat the review's rows.
