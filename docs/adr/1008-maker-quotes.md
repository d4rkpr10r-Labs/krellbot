# 1008 · Paper maker quotes

**Context** An isolated order-book walk measures immediate execution.
Resting quotes also require ownership, lifetimes, replacement and a rule
for when size becomes available.

**Options** Fill at every touch, assume queue priority, or use strictly
crossed opposing depth on later observations.

**Decision** Version `maker_cross_v1` joins both sides at the best recorded
prices when supported by inventory and cash. Reserve the quote and fee
before opening a bid. Only a strictly crossed later book can fill a quote.
Use the depth walker for quantity and the resting price for cost. Keep
the remaining quantity through partial fills. Cancel before replacement.
Recorded freezes withdraw bids before matching and permit offers. At the
last observation cancel every unfilled remainder.

**Consequences** A sequence of gaps, repeated snapshots or stale source
sequences cannot establish new executable size. Reject that interval.
Cash and units belong to one isolated replay. Estimated paper fees and
marks at the last bid are conservative modeling choices. Queue position,
execution priority and intervening market changes remain unknown.

**Reversal** Disable the replay route. Keep the versioned ledger and
book digests so saved experiments remain interpretable.
