# 0810. Inspect blocked decisions across the armed interval

## Status

Proposed for V-10.

## Context

A single classification per bar cannot represent two simultaneous
blockers, or a gate on one side of a signal disagreement. Looking only
at the displayed page can also hide the first refusal.

## Decision

During an explicit comparison, collect evidenced blockers before paging.
Retain the primary journaled gate for an actionable unfilled paper
signal and the replay engine's stop-bar and funding rules independently.
Use the same paper gate precedence as attribution. An unexplained
missing fill, ambiguous tick or truncated dataset cannot prove a
refusal. A new or untrusted reason gets an explicit unknown rule.
Keep the original classification and the legacy, unpaged API unchanged.

## Consequences

The response adds a short entry per blocker plus a dictionary of
rules. The UI filters across the interval, rendering up to 20 at a time.
Opening a blocker selects its global input index. A changed comparison
identity prevents cross-page navigation. No tick, order or account is
modified.
