# 1125 · Local event replay history

## Context

An operator returning to a past simulation needs its exact order limit,
the book that was available on that observation, and the fee paid.
The portable evidence names hashes but omits the inputs by design.

## Options and decision

Restoring the previous screen would trust a cached result. Keeping only a
file path would depend on a mutable location. Instead, opt in per replay to
a private v1 file containing the canonical recording, strategy, execution
assumptions and expected recording and evidence hashes. Write atomically
under the local home and exclude the root history directory from home
backups, including alternate casing on Windows. List only opaque references
in Markets using the KRELL-SIGNAL-20261010 disclosure pattern.

On open, authenticate, snapshot the bounded file and verify its SHA-256.
Use the ordinary isolated simulator and local forecast holdout checks.
Saving and opening share the bounded import slot. A disconnect or shutdown
stops the next read or observation, and the slot is released when the worker
ends. Recheck the current holdout before saving or returning a result.
Check a local digest covering the evidence manifest and every displayed
step, including waiting limits and intermediate balances, before returning results. Project only selected values from each tick.
The recorded best ask precedes any simulated queue consumption.

## Consequences and reversal

Each saved simulation takes local disk space and a reopen costs one replay.
The digest verifies reproducibility, not input provenance. A changed engine
can leave a file unverifiable. No portable evidence fields change. Remove
the opt-in control and history endpoints to reverse. Removing a private
file forgets that entry without changing a pack, paper run or receipt.
