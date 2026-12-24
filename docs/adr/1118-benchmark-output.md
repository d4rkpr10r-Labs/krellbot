# 1118 · Preserve the evidence behind printed measurements

## Context and options

The CI smoke files reside in temporary storage. Reading a bare duration
later loses its revision, host and evidence. Replacing the existing final
summary would break readers. Printing every full-run document would
duplicate large artifacts in logs. Checking a path only before a long run
also leaves a race with another writer.

## Decision

Use a versioned JSON line before the existing summary. Include the digest
of the exact UTF-8 file bytes and the shared workload, machine, revision,
row count and simulation digests. Include the original document only for
NS20 smoke, whose two rows can then be recovered from the log. Emit after
exclusive file creation and before any comparison that can fail. Preserve
the verifier, thresholds and final summary.

## Consequences and reversal

The line binds an observation to an artifact and does not assert a pass.
Use the command exit status. Record only the measurement fields already
present in the public file. Keep each raw result under a new name.
To retire this log format, retain the artifacts and their exclusive
write protection, and switch readers before removing the extra line.
