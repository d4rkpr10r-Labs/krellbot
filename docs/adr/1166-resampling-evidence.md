# 1166. Verify the original inputs to seeded backtest studies

## Context

A successful local job still returned a study after editing the first
trade’s net profit and return. The receipt hash and 17-trade count stayed
the same, while observed loss changed from 9987.77 to 7748.82. The
receipt holds aggregate metrics and a sampled equity curve. It cannot
reconstruct each trade, entry signal or next bar.

## Options

Recomputing statistics from the current analytics file could repeat
a damaged value. Replaying a strategy requires the original inputs and
can encounter a different engine or a locked holdout. Extending the job
file would break the existing four-field storage contract.

## Decision

Write a separate versioned SHA-256 commitment under
`research-statistics/` for a successful local backtest. Bind the job,
run, receipt and original ordered study inputs, including the trace.
Verify the requested snapshot against this record before resampling.
Keep the existing study hash, receipt bytes and model unchanged.

## Consequences

Changed, missing or unreadable evidence makes only the study unavailable.
Older jobs have no independent commitment. Keep their receipts and
analytics readable and explain when a fresh development run is needed.
Never backfill from unverified files. A local digest detects inconsistent
files but cannot authenticate a writer who can replace all evidence.

## Reversal

A later job format can store this commitment alongside the result.
Retain a versioned reader for existing records and the same checks on
study requests.
