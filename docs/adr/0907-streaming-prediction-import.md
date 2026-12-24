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

Run one import at a time. It holds its place from the first byte until its
replay thread ends. A stalled upload gives it back after 60 seconds without
data. The replay runs on a worker thread, so other requests stay
responsive. When the client leaves, the replay stops at its next
observation. Capture keeps 20 levels. Only replay accepts 50.

## Consequences and reversal

Disk use includes the incoming file, the canonical frame copy and the
temporary ledger. Metadata, offsets and decisions grow with frame count.
The temporary files have no name on POSIX and are deleted on close on
Windows, so a crash leaves no copy behind. A request ends its own temporary
files. Replay time grows faster than the frame count, because the isolated
ledger reads its rows again at each check. A full-size file takes tens of
minutes. Comparing or rerunning a large recording sends the file again.
Removing the import route and large-file control restores the small request
workflow. Keep the v1 file reader.
