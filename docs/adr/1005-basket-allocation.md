# 1005 · Shared paper basket

**Context** Independent single-asset runs can spend the same cash twice.
Target weights mean something only for one marked portfolio with one cash
balance.

**Options** Combine isolated results, allocate in an arbitrary purchase
order, or solve the funding after turnover costs in one synchronized
replay. On each bar, either let a stop reached by the bar's low take
priority over the trades at its open, or run the bar in time order.

**Decision** A 1.1 basket names an explicit signal market. Its preceding
closed bar drives orders for every market at the next open. One venue and
one quote asset fund every leg. Refuse pairs that name one asset twice,
mixed quotes, unaligned bars, weights that do not total exactly 100 and
asset weights above the pack's account cap. Rebalance only when drift at
the open exceeds the band. Solve the equity left after fees exactly, sell
each excess, then buy each shortfall in symbol order without spending more
than the cash on hand. Quantities round down to whole lots. Each asset
keeps the pack's percentage stop from its purchase price, and a later
purchase never lowers it. Each bar runs in time order, and the open uses
only what is known at the open. A holding that opens at or below its stop
sells at the open. On an exit bar every other holding sells at the open as
well. An entry rebalances only on a bar where no holding opened at or
below its stop, so nothing is bought straight back. During the bar, each
holding whose low reaches its stop sells at the stop, including a stop
that a purchase at this open set. A stop reached by the low never cancels
the open's trades, which happened first. In a recorded frozen bar only
sales, stops and exits run. A forward paper account's close acts as an
exit at the first open after the request: each holding its stop has not
sold at the open sells there as a manual exit, and nothing buys. The
receipt declares these rules as their own model, `basket_next_open`,
because the backtest's `next_open` treats stops differently.

**Consequences** The replay's cash, holdings, decisions and fees are
inspectable, and cash rebuilds exactly from the fills with at least 60
significant digits. A fixed decimal context makes results independent of
the caller. The ledger never rounds: a replay that needs more digits is
refused. Prices, rounding, stops and freezes can leave the portfolio
outside the band at the close, and the result says so. No executable size
is inferred. The one-shot replay cannot arm or write to an account. A
forward paper account ([1011](1011-forward-paper.md)) replays the same
engine over the bars sent to it with one cash balance for the basket.
Until a close sells, its result is the one-shot replay of those bars, the
ones that could not buy frozen. At most 100,000 fills bound one call.
Strategies replays a saved, validated basket through the local
basket-replay route; no command calls it. Only verified 1.1 basket fields
enter it, and every other engine refuses a basket as it refuses any 1.1
plan.

**Reversal** Remove the engine. Keep the schema field, the arming refusal
and prior receipts readable. Change future execution assumptions under a
new model.
