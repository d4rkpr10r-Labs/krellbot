# 1147. Bound SQLite header reads

## Context

Every fresh operational connection used to copy the entire database into
Python to check the first 16 bytes. It also tried to create the parent
directory after reading an existing file. Both costs recur across the
checks in a single paper tick.

## Decision

Read up to 16 bytes from the unbuffered file. Create parent directories
only for a missing file. Empty files remain eligible for initialization.
Short or wrong signatures fail closed. A matching signature still goes
through SQLite's own checks and migrations. Reusing connections or caching
validation would change the lifetime of reads across commands.

## Measurements

Two offline, single-process probes compared `718a07be` with this change
in fresh Linux homes using CPython 3.13.5 and a fixed clock. The probe
counted bytes returned to Python for `ops.sqlite` and calls to
`Path.mkdir` from `OperationalStore.connect`.

| Fixture | Header reads | Bytes before → after | Directory calls before → after |
| --- | ---: | ---: | ---: |
| J10 ETH, 24 ticks | 101 | 1,216,512 → 1,616 | 102 → 1 |
| Paper invariants, seed 0, 108 ticks | 449 | 6,615,040 → 7,184 | 450 → 1 |

For each fixture the SHA-256 digests matched for the ordered ledger rows,
wallet files, journal and fill model records. All calls to `os.fsync`
reached the OS, 242 for J10 and 1,062 for seed 0 in each version.
These counts do not predict the duration of a hosted Windows run.

## Reversal

Restore the earlier read and directory call in `connect`. The schema,
write protocol, locking, connection lifetime and stored bytes are unchanged.
