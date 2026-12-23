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
including its own cutoffs, completeness flag and source notes. Associate a
trade with an observed candle only when its timestamp falls within the
fixed period ending at the candle timestamp, including the start and
excluding the end. Reject overlapping periods. Preserve unmatched trade
identities and explicit uncovered time spans. Never impute bars or depth.

The workstation serializes the archive once and reports its byte count
and SHA-256. An authenticated preview can keep at most eight distinct
entries in process memory across all sessions, each at most 4 MiB.
Confirmation needs a matching session, ticker, digest and CSRF token.
A local atomic write saves those bytes. A file this import wrote but
cannot read back exactly is removed. Repeated confirmation will verify
an existing archive and refuse to overwrite one with different contents.
Downloads recheck the file size, digest, format and market identity.

## Consequences

A stale or evicted preview requires a new read. The local archive is
independent of capture, paper state and trading journals. Pagination can
be complete despite sparse or missing data. Archives are price research
inputs only. The separate recording preview counts apparent book objects
and gaps in the browser. Existing server replay validation remains
authoritative for submitted book recordings.
