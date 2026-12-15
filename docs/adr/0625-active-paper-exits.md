# 0625 · Preserve the active paper arm's exit rules

## Context

A numbered arm already retains a local copy for managed exits after stopping.
While still armed, changing or deleting the source file could delay a scheduled
sale indefinitely or change the candle interval used for an immediate close.

## Options and decision

Trusting the path lets later edits change an existing position. Suspending every
check also suspends protection. Bind the numbered paper arm to the bytes that
passed validation, verify the source again when saving and before buying, and
use the digest-checked copy only for exits if the active source no longer matches.
Read the same rules for clock intervals, stops and automatic exits. Keep the
saved pause and freeze state independent of this temporary hold.

Preserve the existing missing-stop recovery when an active rule cannot
be verified. Use the price recorded on entry or leave the price unknown
if no such evidence exists. Report the critical stop alert in either case.
Suppress a second raise in that repair tick so the fallback price remains
observable. Timed exits still run on the verified schedule, and later ticks
can still raise a resting stop.

## Consequences

This adds local file reads at entry. It changes neither replay formulas nor the
live authorization policy. A legacy unnumbered arm continues to use its file
until it transfers to a pinned manager. If neither copy is verifiable, a local
operator must restore the strategy. The digest cannot authenticate a replacement
of the entire home.

## Reversal

Stop new entries and close any affected positions with the verified rules.
Restore the previous readers only once the original files have been reconciled.
No persisted format changes are required.
