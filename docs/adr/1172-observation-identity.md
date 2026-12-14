# 1172. Validate recording identity before counting observation age

## Context and options

A recent timestamp could count toward the D-05 coverage target when a
recording lacked its source or format. Polymarket market and book fields
could agree on the same invalid tokens. Checking only new captures would
leave those archived records eligible for p95. Replacing a bad latest row
with an older one would conceal the failed observation.

## Decision

Check the existing v1 recording fields, provider-specific source or fixture
label, and watched market at capture and when reading age. Use replay’s
canonical Polymarket checks for the condition, protocol version and
distinct outcome IDs, including the book mapping when present. Capture
requires one frame in an array. Replay requires at least two frames
and retains its existing upper bound.

## Consequences

An invalid capture spends one budgeted attempt and records a gap. An
invalid latest row adds one unknown and one shortfall to the complete
watchlist and withholds p95. A valid observation with no book remains
available as history and has unknown book age. Legacy Kalshi fees and
Polymarket v1 and v2 token mappings keep their existing readers. Historical
data stays untouched. No execution, fee or measurement threshold changes.

## Reversal

Restore the previous single-frame reader and inline the shared identity
check in replay. Retain existing gaps and archived evidence without
migration.
