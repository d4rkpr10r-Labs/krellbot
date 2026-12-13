# 0405 · Report observation age without hiding gaps

**Context** Fast local receipts may contain old books. Calculating p95 over just the responding subset can hide complete provider outages.

**Options** Use fetch duration, book time alone or the oldest evidence required to interpret the book. Use the oldest evidence.

**Decision** Each scheduler pass computes age from the older market or book observation, with a nearest-rank p95. Unknown histories, missing books and clocks ahead of local time count toward shortfall. Publish no p95 with missing coverage. A watch misses the service target at 30 seconds. This is separate from the existing execution freshness check. Persist per-provider backoff across restart, honoring Retry-After or exponential delay, whichever is longer.

**Consequences** The initial sweep reports incomplete coverage until every contract has been read. The mocked release gate includes every complete sweep, including overdue markets. Unknown coverage is visible separately. An old or future book cannot support a fresh capture. Observations never authorize simulated fills.

**Reversal** Keep the underlying recording and minute keys. Consumers can ignore the new age section while the worker retains its safety checks.
