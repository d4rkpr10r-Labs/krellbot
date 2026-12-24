# ADR 0811 · Complete tick storage before comparing runs

## Context and alternatives

Each tick constructs several temporary operational stores. The 24-bar
ETH fixture left 102 SQLite connections awaiting collection. Collecting
them during a read could checkpoint earlier writes and change the files
under a read-only comparison. Waiting for collection in tests would leave
the same lifecycle issue in the workstation.

## Decision

Give the synchronous tick a thread-local cleanup scope. Register only
stores constructed inside that scope, closing their local connections on
normal and exceptional exits. A nested tick restores the outer owner.
Opening a connection that fails its initial setup also releases it. The
scope never closes pre-existing stores or a connection on another thread.

## Consequences and reversal

The last writer can checkpoint at tick completion. No ledger transaction,
order, migration or comparison behavior changes. A separate active writer
keeps its log. Tests hold the actual handles, check exception cleanup and
hash the home including the active log across a comparison. Removing this
scope requires explicit cleanup at every temporary store creation site.
