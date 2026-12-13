# 0813. Record strategy review decisions separately from paper commands

## Status

Proposed for V-07a and M35.4.

## Context

An operator needs a reasoned record of whether to keep, pause or retire a
deployment. Recording a decision must leave the paper account untouched.

## Decision

Use the existing paper-versus-replay projection. It verifies the raw armed
file and computes the canonical pack SHA-256. Key history by canonical
pack hash, venue and pair. Identify a displayed review by its arm, both
hashes, the paper window and counts, the replay dataset, and the linked
research summary if verifiable. Recompute before writing. Keep the
original review key and linked run ID in each entry.

Only accept a short local reason and a fixed decision code under the
existing session, origin and CSRF gates. Serialize the final identity
check and append with the existing nonblocking venue lock, after replay.
Refuse concurrent writes or unreadable history. Replace the file
atomically. Review code cannot dispatch a command.

## Consequences

History follows the same canonical revision across re-arms of a market.
The log captures a snapshot, so another tick may arrive after the
comparison. The operator still uses the existing paper controls
separately. A missing comparison prevents logging. An unverified
historical result leaves the linked summary and run ID unknown.
