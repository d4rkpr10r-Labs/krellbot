# 0824. Show the first disputed field in a frozen BTC decision

## Context

An unchanged cash balance can conceal a different intent, requested
quantity, position, price limit, observation time or reason. A selected
rerun returned both sequences, but the operator could see two apparently
identical traces beneath a mismatch warning.

## Decision

Keep the current verifier's first differing group, its exact values and
the complete traces. The panel lists each differing field in that group.
Borrow the panel's structural comparison for a claimed reproduction, after
both sides pass the existing shape checks. Matching decision and sequence
digests cannot establish agreement if the returned fields disagree.

The panel keeps UTC observation times and exact decimal values. The evidence
contains only its existing public reason codes. Malformed evidence and an
inconsistent claim of agreement both produce the panel's unreadable-answer
alert without displaying either side.

## Consequences

The same evidence is available from joint and standalone BTC studies.
A successful single rerun confirms only the chosen decision. Full-study
verification still checks every decision and the aggregate result.
The transfer format, held-out data policy and private input boundaries
are unchanged.

## Reversal

An alternative view must preserve exact changed values and fail closed
when the reported agreement contradicts the displayed evidence.
