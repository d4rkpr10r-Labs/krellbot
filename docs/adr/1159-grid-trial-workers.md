# 1159. Ordered workers for ordinary grid sweeps

## Context

ADR 0711 bounds parallel walk-forward trials. A standalone parameter and cost
grid still scores every trial serially, even when a user opts into several
research workers. Its final holdout check needs the windows of **all** trials,
including failures and runs against changed bytes.

## Options and decision

Parallelizing entire sweep jobs would allow competing writers. Instead keep
the exclusive job and use the ordered worker pool inside a fixed grid. Each
worker gets a read-only scorer and returns the outcome and its exact scored
window evidence. Preserve the difference between no bars scored and an
unknown window. Only the parent records trials, selects a winner and can
score or reveal the locked holdout, after the pool closes. Continue to run
adaptive searches, new holdout declarations and one-worker grids serially.

## Consequences and reversal

The configured width bounds speculative work. Uncommitted results cannot
publish after cancellation or timeout. A pool failure must not cause a retry
or a confirmation. Process startup and input copies can cost more than the
calculation on small grids. Set KRELLBOT_RESEARCH_WORKERS to 1 to restore
serial execution. No stored format or scoring rule changes.
