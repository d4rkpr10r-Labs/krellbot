# 1170. Read Windows layout directory types together

## Context and options

The Windows Python 3.10 job for R-04a timed out at 35 minutes. A paper
tick checks the home layout before running and the journal checks again
before appending. Each visit previously checked six siblings separately.
Retaining a previous result could hide deleted or replaced directories.
Windows supplies directory type information during enumeration.

## Decision

Each Windows visit checks the home as before, then scans up to 64 entries
for the six exact sibling names. Accept only ordinary directories with
known attributes. Check nested paths directly. The listing closes before
any repair and no entries survive the call.

On missing, differently cased or ambiguous names, reparse points, listing
errors or an incomplete layout, run the original ordered checks and repairs
in full. This also handles a caller allowed to access named children but
denied directory enumeration. POSIX still repairs permissions on each visit.
No state, trading observations, gate results or ledger metadata are cached.

## Consequences and evidence

Fixed-clock offline probes compared the parent tree on Linux CPython 3.13
with the Windows layout and reader branches selected. The probe supplied
ordinary Windows directory attributes and counted Python calls originating
in Krellbot. Each scan replaces up to six direct path checks. An incomplete
home can cost one additional scan.

| Workload | Direct os.stat calls before → after | New layout scans | Ledger reads and commits both |
| --- | ---: | ---: | ---: |
| J10 ETH, 24 ticks | 1,320 → 1,032 | 49 | 106 and 13 |
| Invariants, seed 0, 108 ticks | 5,017 → 3,709 | 219 | 461 and 37 |

SHA-256 matched across runs for ordered ledger rows, paper wallets, daily
loss files, journals and fill model files. The counts measure calls in a
simulation. Hosted Windows CI determines the effect on duration.

## Reversal

Remove the Windows listing and early return. The existing layout loop works
for all callers without migration.
