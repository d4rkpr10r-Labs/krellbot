# 0421. Date the last confirmed paper status independently

## Context

When a position or resting stop is unavailable, a failed status refresh could
leave the previous state visible without telling the operator when it was read.
A stop observation might also predate the status by hours.

## Options

Reuse the stop time, use the time of the most recent request, or date only a
confirmed status response. A stop may never exist. A request may fail.

## Decision

Record the workstation receipt time with the accepted status after the existing
selection and command ordering checks. Show it in local time with a machine
readable ISO value. Keep it and mark the status stale on an uncertain response.
Do not advance it for a position, a stop, a command or a failed request.

## Consequences

The label dates the status read. It cannot certify venue freshness or tell the
operator when a market last traded. Failed initial reads have no time. The value
lasts only for this panel session and adds no persistent data or receipt fields.

## Reversal

Replace the local timestamp with a versioned server status timestamp if that
becomes available. Keep the independent quote and status evidence and the
failure and recovery checks.
