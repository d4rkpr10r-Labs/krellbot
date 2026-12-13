# 0809. Compare stored development revisions on matching terms

## Status

Proposed for V-09.

## Context

A grid or shared-capital portfolio can combine many variants, but its
results do not establish equivalent backtests for saved revisions. A
long trace per selected run would also be expensive to copy to the UI.

## Decision

Use an authenticated, read-only projection under the selected job.
Read compact copies of completed backtest receipts and run identities.
Match all canonical run inputs except the pack hash, then verify the
actual saved revision and its canonical receipt pack hash, run ID and
receipt digest. Require the same job-bound starting cash and ordered
bar timestamps from ADR 0814. Check current holdout locks for each
candidate. Exclude explicit confirmations, unknown inputs and missing
evidence. Retain the selected job as the first column and the newest
eligible job per other revision. Leave ranking and execution outside
this projection.

## Consequences

The client receives one small row per verified revision, including
simulated performance and benchmark results. Validation reads per-bar
records for matching candidates on request. No trace is duplicated on the
wire, no new job is submitted and no holdout is revealed. A historic
result without exact cash and time evidence cannot be compared here.
