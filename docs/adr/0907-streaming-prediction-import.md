# 0907 · Spill large prediction recordings to private temporary storage

## Context and options

The small JSON replay request is capped at 2 MiB. Raising it to cover all
recordings would materialize the full order-book array in both processes.
A server-side library of uploads would retain private research by default.
When this was decided, a replay of a large file ran for tens of minutes. A
browser or proxy can end a request that receives nothing for minutes.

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
responsive. When the client leaves or the workstation stops, the replay
stops at its next observation, even one that reads no book. An upload
stops when the workstation does. Neither keeps the process alive.
Capture, paired simulation and the other readers of recorded frames keep
20 levels. Only replay accepts 50.

Answer at once with status 200 when the replay is still running 15 seconds
after every frame passed its checks. Then send JSON whitespace every 15
seconds and end with the result. A failure after that point ends the body
with an `error` object that names the status it would have had. Refusals of
the file keep their status codes, because they all come before the first
check.

## Consequences and reversal

Disk use includes the incoming file, the canonical frame copy and the
temporary ledger. The canonical copy escapes characters outside printable
ASCII, so it can reach six times the size of the incoming file. Each
frame's market, fees, instrument and offset stay in memory, so memory grows
with frame count, as do the decisions. A client must read a long response
to its end, because its status line comes before the outcome.
The temporary files have no name on POSIX and are deleted on close on
Windows, so a crash leaves no copy behind. A request ends its own temporary
files. When this was decided, replay time grew faster than the frame count,
because the isolated ledger read its rows again at each check. ADR 0908
keeps that account between checks within one replay. Comparing or
rerunning a large recording sends the file again.
Removing the import route and large-file control restores the small request
workflow. Keep the v1 file reader.
