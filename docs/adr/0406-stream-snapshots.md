# 0406 · Full snapshots before incremental depth

**Context** An out-of-order message, disconnect or changed outcome ID can make a plausible book unsafe for research. Stream and REST sequences are independent.

**Options** Rebuild an order book from unverified intervening deltas, or admit only independent snapshots and fall back to the same bounded REST reads on any ambiguity.

**Decision** Version 1 accepts complete Kalshi dollar and fixed-point quantity snapshots, paired native Polymarket book events, Coinbase exchange snapshots and Kraken v2 book snapshots. Keep native price precision in calculations, remove redundant Kalshi decimal zeroes and never infer missing size. Reject snapshots older than 15 seconds. When there is no native book time, the age starts at local receipt. Report the transport separately. Never reuse a partial book, change historical recordings, or route a stream to order placement.

Choose streaming by default only when the same locally paired workload has at least 30 complete trials without failures and strictly lower p95 age. Unknown, tied, incomplete and unmatched evidence select REST.

**Consequences** Sparse streams and unavailable authenticated feeds can cause frequent REST fallback. Receipt age does not measure provider-side delay. Measurements cannot confer trading qualification.

**Reversal** Selecting REST disables stream reads. Version any future incremental model before retaining partial state across frames.

Spot stream snapshots carry schema `stream/1` and no exchange sequence. A Coinbase REST observation still requires its original native sequence. Compare it with the most recent sequenced snapshot across intervening stream observations and gaps. An auction book never qualifies as continuous depth.

## First data frame

Within the existing time budget the reader examines at most eight frames,
skipping only recognized subscription acknowledgments and heartbeats.
The first other frame ends the read. If it is a delta, a malformed book,
or a snapshot for another instrument, the sample falls back to REST once.
Even a valid snapshot queued immediately behind it is ignored. This avoids
selectively skipping contradictory market or token evidence. The next
sample starts a new connection.
