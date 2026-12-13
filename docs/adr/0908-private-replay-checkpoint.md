# 0908 · Reuse the committed ledger prefix within one private replay

## Context

The full 10,000-frame acceptance run took 1,583 seconds on the shared
Linux worker. Opening the operational store for each command reads the
database file and checks migrations on every observation. Projecting a
growing ledger from row one for every balance, observation and funding
check did 1,623 row applications on 32 synthetic observations.

## Decision

Limit reuse to a fresh, exclusive, single-threaded replay session. The
temporary store opens once. A partial index covers unfinished requests
in this file only. Retain the ordinary transaction, entry gate, recovery,
accounting, matching and settlement paths.

Preserve the last committed row ID and its projected state. Copy that
state before applying later rows in ID order with the existing ledger
reducer. Never advance the checkpoint during a writer transaction. Copy
again on promotion so a returned object can be mutated independently.
Reject another store, another account or a pre-existing database.

## Consequences and reversal

Memory includes the current private account. Copy cost depends on its
size. This relies on no external writer or history replacement within
the temporary session. Workstation commands still open their own store
and project full history. Any mismatch of ordered decision or cash
digests invalidates the optimization. Reverting the private session
restores the original projection without migrating any persisted data.
