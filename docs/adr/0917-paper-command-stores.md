# 0917 · Close temporary stores when an explicit paper command ends

## Context

The scheduled tick has a local SQLite cleanup scope. An explicit paper close and a manual reconciliation can run outside that tick. Retaining their database handles demonstrated one open connection after a close and two after reconciling a simulated interrupted entry. Delayed collection can leave a checkpoint to a subsequent read.

## Decision

Use the [existing scope](0811-tick-store-lifetime.md) for an arm in paper mode at explicit close and for an explicit reconciliation with the local paper venue. Exit the scope before releasing the venue lock, including on a raised exception. Keep existing caller-owned stores, other threads and other venue implementations outside the new scopes.

## Consequences and reversal

The last writer can complete its checkpoint promptly. No change to eligibility, order handling, recorded decisions, transaction boundaries, live authorization or the release policy. The scope can be removed when every temporary writer is released individually.
