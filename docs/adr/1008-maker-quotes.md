# 1008 · Paper maker quotes

**Context** A depth walk shows what one order could take from one recorded
book. A resting quote also needs a place in line, partial fills, cancels,
inventory limits and reservations across later books, with evidence for
each step. A first version of this replay filled one quote twice from the
same displayed ask, filled only on a strict cross, cited no book and marked
profit at the bid.

**Options** Fill at every touch and ignore the queue. Fill only on a strict
cross. Infer trades from shrinking size. Or fill only from displayed
opposing size at or beyond the quote, bound the queue by displayed size,
and keep taken size spent as the grid replay does.

**Decision** Version 1 of `maker_book` places a bid and an offer at the best
prices of one book and matches them against later books only. A quote fills
at its own price, in whole lots, from opposing size shown at or beyond that
price, once no recorded size can be ahead of it. The queue bound starts at
the size shown at the quote's price. It drops to the size shown there, or
to zero when that price shows nothing inside the shown levels, and never
grows. Recorded books are never crossed or locked, so opposing size at the
quote's price always meets a bound of zero: the bound explains each fill and
each wait. Shrinking size never counts as trading. Size taken stays spent
while its price is shown (`execution/grid.Depth`). Fees use the paper taker
rate, exactly, in the depth walk's decimal context, which traps any
rounding. A bid reserves its cost and fee, and an offer reserves held
units. Quotes are placed and cancelled at once, with no latency. A freeze
withdraws the bid before its book is read. The last book cancels what is
left. No profit or loss is reported.

**Consequences** Results are deterministic, local and independent of any
wallet and of the caller's decimal context. Only an unbroken run of
distinct, on-time books among the latest 64 is used. Anything else refuses
the window. Fills are bounded by displayed size: hidden size, trades
between books and the real queue stay unknown, so a replay can miss fills
that happened but never adds one without a recorded level. Each fill names
its book digest and levels. The route is session-gated, reads the archive
read-only and writes nothing. The `depth_constrained` model and the depth
walk are unchanged.

**Reversal** Remove the route and the module. Receipts stay readable by
their model id and version. Change fill rules only under a new version.
