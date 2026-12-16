# ADR 0807 · Align executions by observed bar time

## Context and alternatives

Paper clocks and research windows can differ. Using an array offset
would move trades across missing candles. Substituting the current replay
for a missing backtest would imply evidence that was never recorded.

## Decision

Project a timestamp window from the matching completed research job
after checking its run ID, receipt hash and data digest. Require a unique
trace timestamp and matching recorded candle values at trace precision.
Use a separate unknown state for missing fill records. Share one cursor
across the three lanes and the existing decision inspector. Place fills
at execution time for both research modes, and on the accounting tick
for paper.

## Consequences and reversal

A batch member without a single-run trace cannot provide this lane.
A sparse file alone cannot distinguish no trade from a missing row.
Save a separate SHA-256 of the job ID and complete fill map for comparison.
Changing the fill payload or job schema would change pinned evidence.
A missing or mismatched checksum leaves absent and empty rows unknown.
Keep independently readable legs visible. This detects accidental loss,
not forgery, and never supplies execution inputs. Removing the checksum
reader leaves empty rows unknown on every archive.
This view cannot establish identical starting balances or execution
quality. The optional reader and cursor can be removed independently
without changing stored jobs, the wallet, or legacy comparison responses.
