# 0618 · Evaluate loss on a protective paper close

## Context

An operator sale can cross the workstation loss limit on the exit fee alone. A subsequent scheduled tick may never occur. A public lot can also leave base dust whose last observation dates from an earlier tick.

## Decision

Complete protective execution before checking the resulting loss. For an executed paper sale, use the last closed candle already read by the close command to refresh any residual holding. Reuse the ordinary mark validator. The actual fill price never substitutes for the observed close. Recheck the loss policy before releasing the venue lock after a changed paper close. This includes a stop that filled while the operator command was in progress.

## Alternatives, consequences and reversal

Checking only at the next admission would leave the operator looking at a breached limit without a freeze. Checking before the sale would miss its cost. A denied close still leaves no execution evidence. Existing exits and settlement remain available while frozen. No live authority or execution rule changes. Reversal removes the two calls from the paper close path. Existing freezes still require deliberate release.

## Contention after settlement

A completed sale cannot be undone by a delayed risk check. Report the pending
check in the command message without changing its code, quantities or effect.
This also covers a stop observed during the initial snapshot. Never hold the
entry lock across a venue request. A subsequent admission under the lock
evaluates the current loss before allowing a buy. There is no promise of an
immediate durable freeze while the lock is busy.

## Receipt identity

Keep the receipt and warning together through a same-market status refresh.
Clear both when the confirmed market, mode or pack changes, or the strategy
is disarmed. A new command still clears its predecessor. This is a transient
confirmation.

Market and pack alone cannot distinguish a re-arm between status reads.
The session-gated paper status response now supplies the home's existing
arm number in the X-Krellbot-Paper-Arm header. The JSON contract stays
unchanged. Compare the exact decimal strings, including beyond JavaScript's
safe integer range. A changed or lost number clears the receipt. Two
legacy reads without an arm number still have only market and pack
grouping. This is transient display metadata, never command authority.
A page reload does not reconstruct the receipt. Removing the header
restores the weaker legacy grouping.
