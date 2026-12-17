# 1208. Review coverage before freezing a forecast sample

## Context

A single lock freezes both partitions and their original midpoint evidence.
A missing midpoint can never be repaired in that sample. Two eligible rows
can produce a valid split while both partitions fall below every reporting
floor in ADR 1206.

## Decision

In Markets the first lock action is a read-only preview. Use the same
grouping, embargo, purge rules and archived midpoint binding as the eventual
lock. Return the boundary, purged count, per-partition counts and sparse
flags. Do not compute errors, intervals, calibration, outcomes or directional
claims. Neither targets nor event identifiers leave this preview.

An opaque HMAC binds the session and candidate contents under a process-only
secret. An ordinary public hash could let a reader guess a hidden outcome
and test its hash. A restart invalidates old tokens. The confirmation checks
the candidate again under the writer lock. Reject a different sample,
session, boundary or previously frozen sample. Require a separate checkbox
when either sample has sparse coverage. Both sides must contain an eligible
forecast. The test reveal remains separate.

Use the existing CSRF-protected POST route with an explicit workstation
action. Reject unknown and repeated actions. A request carrying browser
fetch metadata cannot take the legacy direct lock path. Preserve the
direct client contract for existing callers without browser metadata.
The browser and server ship together.

## Consequences

Previewing does the same archive reads as freezing. It never creates a
holdout or calls the scoring engine. A changed observation can invalidate a
preview. Operators may review a new boundary before confirming. Sparse
confirmation grants no exception to the counts-only policy.

## Reversal

Any future API change must keep the original frozen format readable and
preserve explicit review before a workstation lock. Keep independent test
reveal and existing score thresholds intact.
