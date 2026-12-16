# ADR 1148 · Preserve an unchanged paper config

## Context

The tick must reload and save armed records even when the position looks
unchanged. An earlier check could miss a concurrent command or replacement
arm. Replacing identical bytes also creates a temporary file and forces
storage flushes on every flat tick.

## Decision

Keep the save lock, conflict handling, arm numbering and bookkeeping. Reuse
the exact bytes read under that lock. Keep the existing file only when both
the final payload and the recognized paper fields reproduce those bytes.
Require an exact loaded config with distinct paper arms and no live flag.
Unknown fields, coercions, merged edits, missing or malformed files and
noncanonical encodings take the usual atomic write path.

Require a regular file with a single link. On POSIX the owner must match
the process and the mode must be 0600. On Windows exclude read-only files
and reparse points. Directory and ACL policy stay unchanged.

## Evidence and reversal

On Linux with CPython 3.13.5, a fixed clock and a fresh local home per
version, the probe counted all config replacements and actual Python
`os.fsync` calls, including setup, against `718a07be`.

| Offline fixture | Config replacements | Flushes | Matching SHA-256 checks |
| --- | ---: | ---: | ---: |
| J10 ETH, 24 ticks | 25 → 6 | 242 → 204 | 32 |
| Paper invariants, seed 0, 108 ticks | 114 → 21 | 1,062 → 876 | 121 |

Checks cover the ordered ledger rows and every JSON and JSONL file,
including config, wallets, journals and evidence. Every avoided replacement
was byte-identical. These operation counts do not estimate Windows timing.
Remove the condition around `paths.atomic_write` to restore unconditional
replacement. No data migration is required.
