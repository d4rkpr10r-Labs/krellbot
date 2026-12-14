# 0907 · Spill large prediction recordings to private temporary storage

## Context and options

The small JSON replay request is capped at 2 MiB. Raising it to cover all
recordings would materialize the full order-book array in both processes.
A server-side library of uploads would retain private research by default.

## Decision

Use a separate session and CSRF protected request with one JSON options
line and a UTF-8 recording body. Send slices of the chosen file, spool
chunks to temporary storage and decode each observation independently.
Canonical lines and their offsets support hashing in the original order
and loading depth again on demand. Validate all frames before any isolated
execution. Keep the v1 file, duplicate-key and named digest conventions.

## Consequences and reversal

Disk use includes the incoming file, the canonical frame copy and the
temporary ledger. Metadata, offsets and decisions grow with frame count.
A request ends its own temporary files. Comparing or rerunning a large
recording sends the file again. Removing the import route and large-file
control restores the small request workflow. Keep the v1 file reader.
