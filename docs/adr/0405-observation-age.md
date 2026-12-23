# 0405 · Report observation age without hiding gaps

**Context** Fast local receipts may contain old books. A p95 over only the markets that responded can hide a complete provider outage. A worker that keeps asking a failing provider adds to its load.

**Options** Use fetch duration, book time alone or the oldest evidence required to interpret the book. Use the oldest evidence.

**Decision** Each scheduler pass computes age from the older market or book observation, with a nearest-rank p95. A watch misses the service target at 30 seconds. These count as unknown and toward the shortfall: unknown histories, failed latest reads, missing books, books more than 60 seconds older than their capture, and captures stamped ahead of local time. Publish no p95 while any watch is unknown. A closed or settled market has no book. Count it apart and leave it out of the p95. Capture keeps its existing rules, and this is separate from the existing execution freshness check.

Pause a provider only after a rate limit, another error reply, or a transport failure. The transport reports each error reply other than 404 and 429 as a provider error. Missing markets, unreadable replies and the worker's own waits do not count. Persist the pause per provider across restart. It doubles from one second to 64 seconds for failures in a row. It honours Retry-After, read up to 60 seconds, when that is longer. It never exceeds 64 seconds, and a success resets it. An unreadable record pauses one second and is then replaced. A pause that ends more than 64 seconds from now, which a clock step back can leave, is cut to 64 seconds. A paused provider starts no checks or captures, and the other provider goes on. A request already under way waits only for a pause that ends within two seconds. A longer pause refuses it at once. A failure to write or remove the record never discards a reply.

**Consequences** The initial sweep reports incomplete coverage until every contract has been read. The mocked release gate includes every complete sweep, including overdue markets. Unknown coverage is visible separately. An old book stays in the recording but cannot show a fresh age. A future book is still refused at capture. Observations never authorize simulated fills. A pre-open, paused or unknown-state market has no book either, so it counts as unknown until it opens. A pause the worker cannot write is skipped, so the provider may be asked again sooner.

**Reversal** Keep the underlying recording and minute keys. Consumers can ignore the new age section while the worker retains its safety checks.
