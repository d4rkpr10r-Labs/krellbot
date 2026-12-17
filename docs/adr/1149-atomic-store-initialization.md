# 1149 · Publish the operational ledger and its version together

## Context and options

A fresh operational store ran two table definitions and the version insert as three independent writes. This paid for multiple commits before the first caller could start its transaction. An interrupted setup could leave the tables visible without a version. Wrapping every open in a write transaction would also block readers of a current ledger behind an active writer.

## Decision

Use a read-only check for the version table and current version. Respect SQLite’s case-insensitive identifier matching. For an absent or incomplete setup, start one immediate transaction, ensure the version table exists, and read its version again. Another opener may have completed setup in the meantime. If still needed, create the existing ledger and insert version one. Commit both tables and the version together or roll back on failure.

## Consequences and reversal

The first setup has one schema commit. A current store needs no migration write lock. The schema, caller’s separate transaction, WAL mode, synchronization settings, foreign keys, busy timeout and typed fault handling stay unchanged. A failed setup cannot admit a caller’s write. A subsequent open can complete an earlier interrupted initialization.

This is a change to transaction boundaries only. The previous reader can open the same files without conversion. Reverting the boundary would again allow partial setup after an interrupted write.
