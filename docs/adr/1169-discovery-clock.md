# 1169. Start the discovery clock when the request leaves

## Context

A discovery response can spend part of its remaining lifetime in transit.
A delayed React effect also left a newly mounted button enabled before
its timer started. At 51 seconds of market age, a 10-second delay exposed
an enabled action after the 60-second limit.

## Options

Starting at response processing omits delivery time. Comparing browser
and server wall clocks directly assumes they agree. A dispatch timestamp
gives a conservative bound without that assumption.

## Decision

Measure elapsed time from dispatch, sample it in a layout effect and
install the timer before paint. Refresh the same clock again on click.
Keep the exact 60-second boundary and the earlier contract cutoff.
The server independently checks all evidence at submission.

## Consequences

A slow scan can make the display expire early when the server collects
new evidence partway through the request. Reading the feed again checks
the current snapshot. No background scan or submission occurs.

## Reversal

If a later feed protocol measures server work separately, deduct that
verified interval while still accounting for response and rendering delay.
