# 1171. Check paper directories before attempting creation

## Context and options

In a local two-seed run of 216 paper ticks, lock setup, observed marks,
the model journal and wallet publication attempted 1,091 directory
creations. Almost all directories already existed. In contrast, every
mark changed and only one wallet replacement repeated its bytes. Skipping
writes would risk suppressing a real failure. Remembering directories
between calls could miss a removal or replacement.

## Decision

Check each parent directory at the point of use. When it exists as a
directory, proceed to the original file operation. For a missing parent,
a non-directory or an inconclusive check, use the original creation
options. Concurrent creators still use the existing race handling. Keep
the model directory's private mode and best-effort evidence semantics.
Always open and acquire the same lock files. Keep all atomic writes,
flushes, journal bytes and authority checks.

## Consequences and reversal

This removes redundant creation attempts on an established home. It
adds a directory check on first use. As before, removal after the check
can still fail a subsequent file operation. Existing error handling
applies. This change affects no file formats or evidence. To reverse it,
restore the direct directory creation calls.
