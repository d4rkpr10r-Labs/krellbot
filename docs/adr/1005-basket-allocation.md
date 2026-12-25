# 1005 · Shared paper basket

**Context** Independent single-asset runs can spend the same cash twice.
Target weights mean something only for one marked portfolio with one cash
balance.

**Options** Combine isolated results, allocate in an arbitrary purchase
order, or solve the funding after turnover costs in one synchronized
replay.

**Decision** A 1.1 basket names an explicit signal market. Its preceding
closed bar drives orders for every market at the next open. One venue and
one quote asset fund every leg. Refuse pairs that name one asset twice,
mixed quotes, unaligned bars, weights that do not total exactly 100 and
asset weights above the pack's account cap. Rebalance only when drift at
the open exceeds the band. Solve the equity left after fees exactly, sell
each excess, then buy each shortfall in symbol order without spending more
than the cash on hand. Quantities round down to whole lots. Each asset
keeps the pack's percentage stop from its purchase price, and a later
purchase never lowers it. As the declared `next_open` model says, a resting
stop takes priority over the bar's signal fill, also on the purchase bar.
In a recorded frozen bar only sales, stops and exits run.

**Consequences** The replay's cash, holdings, decisions and fees are
inspectable, and cash rebuilds exactly from the fills. A fixed decimal
context makes results independent of the caller. The ledger never rounds:
a replay that needs more digits is refused. Prices, rounding, stops and
freezes can leave the portfolio outside the band at the close, and the
result says so. No executable size is inferred. The replay cannot arm,
share a forward wallet or write to an account. At most 100,000 fills bound
one call. It is a library function: no route, screen or command calls it
yet. Only verified 1.1 basket fields enter it, and every other engine
refuses a basket as it refuses any 1.1 plan.

**Reversal** Remove the engine. Keep the schema field, the arming refusal
and prior receipts readable. Change future execution assumptions under a
new model.
