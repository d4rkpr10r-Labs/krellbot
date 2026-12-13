# 0032 · Pair the first and second research runs

## Context and options

A repeated backtest can reuse a process, a browser or a filesystem cache.
A machine reboot before each sample would measure a different operation
from running a strategy in Research. Repeating the original end-to-end test
alone would measure only the first job in each new home.

## Decision

Each NS20 pair uses an isolated home, a new workstation and a new browser
worker. Cold measures the first click on Run through the visible summary.
Warm repeats the same research submission in that session. The host file
cache is left alone. Run 30 pairs serially for the full benchmark.
Capture the nominal ledger at the end of the engine loop in a test-only
subprocess. Hash the stored trace, fills, receipt and balances after the UI checks.

## Navigation revision

The original scroll probe slept for 200 ms and could time a stale detail.
Version 2 requires the destination timestamp inside each scroll timer and
the selected state plus its unique displayed close inside the detail timer.
Check the close against the generated CSV before measuring. Regenerate
both control and candidate. Keep the v1 records separately as history.

## Consequences and reversal

The measurements include rendering and polling. A pair with different
evidence is invalid. Only compare matching machine and workload versions.
To change the measurement boundary, version the workload and record new
control data on the same runner. Removing the observer requires no change
to a stored strategy, receipt or public release.
