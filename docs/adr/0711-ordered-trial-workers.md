# 0711. Ordered commits for parallel trials

## Context

An expanded walk-forward can contain 4,096 in-sample trials. Parallel
completion must not change which declared trial wins a tie, reorder
research evidence or introduce a new holdout writer.

## Options and decision

Running whole folds in parallel would score later windows before earlier
out-of-sample checks. Instead parallelize independent in-sample trials
inside one fold. The normal scorer accepts a read-only mode that receives
no holdout writer. The parent admits at most one trial per worker ahead,
drains outcomes in declaration order and retains selection, cancellation,
progress, persistence and out-of-sample checks. Existing holdout locks
remain readable from every worker. New declarations always run serially.

Use spawned processes for an importable Python entry point, and threads
for frozen and interactive launchers. The whole job occupies the parent's
research pool, preventing nested jobs from multiplying the worker budget.

## Consequences and reversal

Already dispatched calculations can finish after cancellation. They cannot
publish results on their own. Large datasets can multiply memory use and
small jobs may spend more time starting workers than scoring. Return to one
worker or the standard profile to use the previous serial execution path.
