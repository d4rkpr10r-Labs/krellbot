# 1156. Borrow the preflight connection for paper ledger reads

## Context and alternatives

Intent resolution, entry checks and fill audits read the ledger after
different callbacks. Opening a full operational store at every read repeats
WAL and schema setup. Caching rows could hide newly committed intents.
Pooling across ticks could outlive a home change or delay checkpointing.

## Decision

Only a paper-only build ticking exclusively paper arms without a live-state
restriction may borrow its preflight connection. SQLite autocommit supplies
each fresh query. Writers keep separate stores and transactions. The tick
closes its stores on return or exception. Other builds, mixed arms and
operator commands keep their existing connections.

Recheck the database and known WAL identities after callbacks. Reject
disappearance, replacement, truncation below the SQLite header size and
damaged signatures. Use an independent operational opener on creation,
unavailable file IDs, missing initial WAL, changed size or timestamps, or a
pending transaction. This revalidates changed stores and avoids borrowing
a transaction snapshot. Unknown obligations hold entries. A failed paper
audit reports a refusal and fails the tick.

Check the header even at equal timestamps. Windows reads 16 bytes. On
POSIX, closing a raw descriptor can release another connection's locks.
For these paper reads SQLite's VFS opens a fresh private, read-only
`immutable=1` probe for `PRAGMA page_count` and closes it immediately. This
checks the main file even when a valid WAL page would hide damage. A racing
file change can cause refusal. The probe never reads ledger rows. All row
queries still use ordinary locking and WAL visibility.

## Evidence and tradeoff

Fixed-clock Linux CPython 3.13 probes against `cd3a0a7c` used fresh offline
homes. Full opens decrease, while POSIX adds short header connections.

| Fixture | Full opens before → after | POSIX headers | Total opens after | Ledger SELECTs both | Commits both |
| --- | ---: | ---: | ---: | ---: | ---: |
| J10 ETH, 24 ticks | 102 → 39 | 95 | 134 | 106 | 12 |
| Paper invariants, seed 0, 108 ticks | 450 → 147 | 431 | 578 | 461 | 36 |

SHA-256 digests matched for ordered ledger rows, every paper wallet,
journals and fill model records. A subprocess verified the outer writer's
main and WAL locks during and after the reads. Selecting the Windows reader
on Linux yielded 39 and 147 total connections with matching hashes. Hosted
Windows duration still requires measurement.

## Reversal

Restore independent operational stores at each read and remove the scoped
reader. No persisted data or schema change is required.
