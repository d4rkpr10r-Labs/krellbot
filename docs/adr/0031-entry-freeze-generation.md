# ADR 0031 · Order entry freezes across workstation processes

## Context

A scheduler, a tool and a user can act on the same paper home. A boolean cannot distinguish an uninterrupted observation from a freeze followed by release before the next tick.

## Options considered

An in-memory sequence misses other processes. A timestamp can repeat or go backwards. A SQLite-only gate leaves the file-backed spot engine and older readers without a common decision point.

## Decision

Use one home-level kernel lock shared by freezes, releases and the final local commit of a new entry. Read the generation before doing work, then compare under the lock and retain the lock through commit. Keep network reads outside it. A writer that committed first stands. A freeze that won invalidates every earlier uncommitted generation, even after release.

Advance an atomic, versioned generation file on every engagement and effective release. Keep the legacy kill file byte-compatible. Write it first when freezing and remove it last when releasing. Either engaged record freezes entry. A corrupt generation refuses release and must be recovered from a known-good home.

## Consequences

A fresh home starts at zero. A legacy frozen home remains frozen. A crash between file writes leaves entry blocked. The authenticated read endpoint exposes only the generation and state. Existing release and live authorization gates remain in force.

## Reversal

Quiesce writers and invalidate all retained entry intents before reverting. Keep the legacy kill file engaged until the operator reviews the restored home. Preserve the generation file for the next upgrade.
