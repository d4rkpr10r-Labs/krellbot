# 1116 · Review a forward grid or basket plan beside it in Strategies

## Context

A forward paper account runs a validated grid or basket revision on bars
the owner sends ([ADR 1011](1011-forward-paper.md)). Main starts these
accounts through the API only, so the owner reads the plan in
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
price paid and the exit selling everything at the next open. Both say the
fee is the only cost, that the whole cash can be lost over repeated
trades, and when an account bar may buy. Both say that a bar where an
indicator in the rules has no value buys nothing and cannot sell by the
exit rule (`pack/evaluate` calls it warm-up and never reads the exit),
while stops still sell; that neither kind goes short; and that the
account closes itself near its engine limits.

Only exact plans are read: the schema's key sets and limits, prices
compared as exact decimals, weights summing to exactly 100 and asset
targets within the account cap. Basket pairs are read as
`research_portfolio.market_identity` reads them; a reading the mirror
cannot be sure of shows **Unknown**. The detail panel uses the review's
size and loss rows for these plans, drops the single-order notes and
hides the scheduled market's costs.

`forwardPlanExamples.json` holds the examples and the five rows the
review shows for each, which the frontend tests pin to the reader.
`tests/test_forward_plan_review_matches_the_engine.py` replays the
examples for each claim and finds the sentence it proves in those rows. The account rules are pinned by
`tests/test_forward_grid.py`, `tests/test_forward_basket.py` and
`tests/test_forward_commit_clock.py`.

## Consequences

The review never starts, validates or arms anything. The server still
refuses a market, recording or bar it cannot use. Margin plans keep
showing **Unknown**: main has no forward margin account, so no sentence
about one would be true. When forward margin or maker accounts merge,
each adds one reader to `forwardSummary`, its examples to the fixture and
its claims to the engine test. The account screen that arrives with them
can show the same rows with `<SpotSummary bytes=... />`.
