# 0618 · Evaluate loss on a protective paper close

## Context

An operator sale can cross the workstation loss limit on the exit fee alone. A subsequent scheduled tick may never occur. A public lot can also leave base dust whose last observation dates from an earlier tick.

## Decision

Complete protective execution before checking the resulting loss. For an executed paper sale, use the last closed candle already read by the close command to refresh any residual holding. Reuse the ordinary mark validator. The actual fill price never substitutes for the observed close. Recheck the loss policy before releasing the venue lock after a changed paper close. This includes a stop that filled while the operator command was in progress.

## Alternatives, consequences and reversal

Checking only at the next admission would leave the operator looking at a breached limit without a freeze. Checking before the sale would miss its cost. A denied close still leaves no execution evidence. Existing exits and settlement remain available while frozen. No live authority or execution rule changes. Reversal removes the two calls from the paper close path. Existing freezes still require deliberate release.
