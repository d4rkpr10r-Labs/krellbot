# 1176 Show declared entry protections before starting a spot run

## Context

A single-order pack can delay buys after a closed trade. Its review
previously listed only generic reasons for a pause. A user could not tell
whether the selected revision included a cooldown or a loss guard.

## Options and decision

Reading an account would describe a particular position and could leave
the review showing stale lock times after a change of revision. Instead,
use the same declared settings for the single-order and scheduled reviews.
Show the conditions and lock lengths from the revision under **What can
block a trade**. Check the version, allowed fields and bounds as a unit.
Report unknown settings if any part is unsupported or contradictory.
Keep the existing wording when the pack declares no protections.

## Consequences and reversal

The review describes possible pauses. It cannot assert that an account is
locked or predict its unlock time. The execution engine and recorded
evidence still determine each decision as in
[ADR 0603](0603-closed-trade-protections.md). No pack, digest or order
changes. If the protection contract changes, select the matching wording
by version or show unknown until the review supports that version.
