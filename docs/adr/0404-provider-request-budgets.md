# 0404 · Continuous observation rate limits

**Context** A single whole-book observation can read several endpoints. Limiting only the number of watched markets cannot bound provider traffic. Hourly one-shot scheduling can also miss short windows.

**Options** Replace platform timers, approximate work per market, or offer a separate foreground worker with request accounting. Keep the platform timers and add the worker.

**Decision** The opt-in worker admits requests per provider in a rolling second. Persist reservations before public requests, including failures. A request that finds the second full waits for its oldest slot, without holding the lock, and gives up after two seconds. An unreadable record counts as full for one second and is then replaced. Check eligible paper runs first by oldest check and earliest expiry. Use the scheduler’s existing minute request key and run lock. A busy allocation yields its slot. Continue observing stopped or paused holdings and unresolved positions. A run that can still buy is checked every minute. Any other run is checked every 240 seconds, or a minute before a paper loss limit’s price age runs out, but never more often than once a minute. A run that fails is named, and the others and the captures go on. Use remaining capacity for research. No worker can arm a strategy. Only one worker runs in a home.

**Consequences** Runs can wait behind a provider limit. The smallest limit is one request per second. The slowest Kalshi check reads 15 endpoints and the slowest capture reads 14, so each still ends about 15 seconds after its first read. That is well inside the 60 second price limit. Reply time, not the limit, decides the rest. Independent windows leave capacity for the other provider. This limits this worker’s public HTTP activity, separate from other workstation readers. After a clock reversal, spent slots count as just used and free within a second. A holding still adds a ledger row each time it is checked, about once every four minutes. There is no promise of an exchange-wide quota.

**Reversal** End the foreground process. The previous one-shot scheduler still works with the same run IDs and minute keys.
