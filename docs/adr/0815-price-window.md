# 0815. Import the Kalshi price window the operator previewed

## Status

Proposed for D-09.

## Context

A second historical request can cross an archive cutoff, retrieve more
pages or change a candle. Neither prints nor candles establish executable
size. An operator needs to see both coverage and storage cost before saving.

## Decision

Read both historical resources for one ticker and interval using the
existing bounded public or fixture reader. Preserve each normalized result,
including its own cutoffs, completeness flag and source notes. Kalshi's
`end_period_ts` is the inclusive end of a candle, so a candle covers
(previous end, end] and a print exactly at its end belongs to it. Times
compare to the millisecond, so a print later in that second belongs to
the next candle. Associate a trade with an observed candle only when its
timestamp falls within that candle's period, as set out below.

A 1- or 60-minute candle starts one period before its end. A daily candle
that ends at midnight UTC starts exactly 24 hours before its end. Any
other daily end is taken as US Eastern midnight, where a day lasts 23, 24
or 25 hours, so that candle starts at the previous end when that is at
most 25 hours earlier. Otherwise, as for the first candle, it starts 25
hours before its end, so a clock change never invents a gap. The cost is
that after a missing Eastern day, prints in up to its last two hours are
associated with the next candle, and those hours are not reported as
uncovered. Reject ends closer than one period, except an Eastern daily end
exactly 23 hours after the previous one.

A window covers (start, end], like each candle. The provider also returns
a candle ending at the start and prints from the whole start and end
seconds: the file keeps them, lists a print at the start or after the end
as outside, and counts neither. Preserve unmatched trade identities and
explicit uncovered time spans. Never impute bars or depth.

The workstation serializes the archive once and reports its byte count
and SHA-256. An authenticated preview can keep at most eight distinct
entries in process memory across all sessions, each at most 4 MiB.
Confirmation needs a matching session, ticker, digest and CSRF token.
A local atomic write saves those bytes. Files are named by their own
SHA-256, so an import replaces a regular file whose bytes do not hash to
its name, and removes a broken file it wrote. It never replaces or removes
a file that matches its name, a link, or anything outside the folder.
Repeated confirmation verifies the saved file without writing it, so a
failed import can be retried. Downloads recheck the file size, digest,
format and market identity.

## Consequences

A stale or evicted preview requires a new read. The local archive is
independent of capture, paper state and trading journals. Pagination can
be complete despite sparse or missing data. Archives are price research
inputs only. The separate recording preview counts gaps and observations
that have an order book in the browser. Existing server replay validation
remains authoritative for submitted book recordings.
