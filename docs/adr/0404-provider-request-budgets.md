# 0404 · Continuous observation rate limits

**Context** A single whole-book observation can read several endpoints. Limiting only the number of watched markets cannot bound provider traffic. Hourly one-shot scheduling can also miss short windows.

**Options** Replace platform timers, approximate work per market, or offer a separate foreground worker with request accounting. Keep the platform timers and add the worker.

**Decision** The opt-in worker admits requests per provider in a rolling second. Persist reservations before public requests, including failures. Check eligible paper runs first by oldest check and earliest expiry. Use the scheduler’s existing minute request key and run lock. A busy allocation yields its slot. Continue observing stopped or paused holdings and unresolved positions. Use remaining capacity for research. No worker can arm a strategy.

**Consequences** Runs can wait behind a provider limit. Independent windows leave capacity for the other provider. This limits this worker’s public HTTP activity, separate from other workstation readers. A clock reversal cannot replenish a spent slot. There is no promise of an exchange-wide quota.

**Reversal** End the foreground process. The previous one-shot scheduler still works with the same run IDs and minute keys.
