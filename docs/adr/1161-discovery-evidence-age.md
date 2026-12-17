# 1161. Age discovery matches with their market and book

## Context

D-07 checks both observation times on the server. A fresh book can arrive
with older market terms. While the feed stays open, the browser could still
offer a trial after the terms expired. Rows without depth could keep their
match labels until close. D-01 also searched Polymarket condition IDs across
pages while omitting them from the current page preview.

## Options

Poll the server for each visible match, or include the market observation
time in each local snapshot and age it alongside the book.

## Decision

Add the market observation time to the version 1 feed. Use elapsed time
since the read to age the oldest relevant evidence. Warn when evidence
exceeds 60 seconds or the contract closes and disable expired trials.
Older responses retain their available capture and book timestamps.
Use the existing Polymarket condition ID in the browser preview too.

## Consequences

A snapshot can expire before its newest quote. Reading again stays
explicit. The server checks current evidence and holdouts on submission.
No recording digest, paper model or provider request changes.

## Reversal

A versioned feed can replace the timestamps with an explicit expiry if
the server enforces the same checks and older readers can still age their
snapshots. Preview and cross-page search should keep the same ID fields.
