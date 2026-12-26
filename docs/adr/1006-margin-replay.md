# 1006 · Isolated paper margin

**Context** [ADR 0029](0029-shorts-and-perps.md) allows paper shorts and
perpetuals only with funding, margin and liquidation, and missing
instrument economics block the simulation. Spot candles carry none of
them. A contract's terms, its mark prices and its funding or borrow rates
are separate public records.

**Options** Let a short spend its sale proceeds as spot cash, couple to a
derivative account, or replay one isolated position over recordings that
supply the terms, marks and rates. Liquidate at the adverse mark extreme,
or at the price where the collateral meets maintenance. Trigger stops on
marks or on trades. Charge fees in full past the collateral, or only from
what it holds.

**Decision** A 1.1 plan's `execution.margin` names a linear perpetual,
long or short, or a spot margin short, with an integer leverage, isolated
collateral and the model `isolated_mark`. It trades one market with one
immediate-or-cancel market order, the account cap and a percentage stop,
and no mode. A recording's terms must name the plan's venue, pair and
product and the pair's quote currency. Its marks share the trade
timestamps, and it holds one rate for each scheduled carry time. The
closed bar's signal acts at the next trade open. An entry takes the most
whole lots whose exact margin, the notional over the leverage, and fee fit
the account cap. It posts that margin rounded up to 12 decimals, or the
cap less the fee when rounding up would exceed it. Each bar runs in time
order. At the open, carry settles on the opening mark for a position held
before it, positive funding from long to short and borrow interest from
the short. Then an opening mark at or past the liquidation price
liquidates there, a trade open at or past the stop closes there, and an
exit signal closes at the trade open. A forward paper account's close
([1011](1011-forward-paper.md)) takes the exit's place at the first open
after the request: carry, then liquidation, then the stop, then
`manual_exit` at the trade open, and nothing opens from then on. A frozen
bar, or an opening mark that would put a new position at or below
maintenance, refuses the entry. During the bar, a mark extreme at or past
the liquidation price liquidates at that price before a trade extreme at
or past the stop closes at the stop. Stops follow trades, as in the grid
and basket replays. A liquidation pays the trading fee and the liquidation
fee. Every close, whether a liquidation, a stop or an exit, charges fees
only from what the collateral holds at the fill price. Only a loss beyond
the collateral is reported as uncovered, and it is never taken from cash.
A venue that keeps the remaining collateral is stated with a liquidation
fee of at least the maintenance rate, which the allowed terms always
permit: a liquidation fills where the collateral is at most the
maintenance margin, so that fee takes all that is left. A liquidated
strategy can enter again on a later signal.

**Consequences** The sign, timing and cost of carry, margin and
liquidation are inspectable bar by bar, and cash rebuilds exactly from the
fills. A fixed decimal context makes results independent of the caller,
and a replay that needs more than 60 significant digits is refused. One
constant maintenance rate stands for the venue's tiers. There are no price
ticks, minimum sizes, slippage, partial liquidations, insurance fund or
opening borrow charge. A venue that triggers stops on marks gives other
results. Krellbot cannot verify where terms, marks and rates came from, or
that a venue offers the product. Results describe recordings, not market
performance. At most 100,000 frames and fills bound one call. The replay
reads no wallet, arms nothing and sends nothing. Strategies replays a
saved, validated margin plan through the local margin-replay route, whose
1 MiB recording limit holds about 6,700 bars; no command calls it. Every
other engine refuses the plan as it refuses any 1.1 plan.

**Reversal** Remove the engine, its route and its panel. Keep the schema
field, the arming refusal and the model declaration, so prior results stay
readable. Change future assumptions under a new model.
