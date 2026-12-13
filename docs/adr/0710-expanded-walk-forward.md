# 0710. Opt-in 16-fold walk-forward grids

## Context

The existing eight folds and 64 trials per fold limit sensitivity studies.
Rewriting a full ledger with thousands of rows after every trial amplifies
disk writes.

## Options and decision

A larger pack grid would change inspection and lint limits across every
consumer. Keep those limits. The optional `expanded_v1` profile combines
up to 64 declared variants and up to nine explicit cost scenarios within
a hard bound of 256 trials per fold. Retain the original selection,
deadline, disjointness and holdout semantics. Validate the full request
both at submission and before scoring.

Checkpoint completed rows in atomic blocks of at most 16. Bind each row to
its job, trial, position and configuration on recovery. Write the complete
ledger and fold document at each fold boundary before discarding blocks.
An interrupted job can be inspected but never resumes automatically.

## Consequences and reversal

A larger study can consume more CPU, disk and memory. Clearing the checkbox
restores the default limits. Readers can continue displaying expanded
evidence by its profile even if new expanded submissions are disabled.
