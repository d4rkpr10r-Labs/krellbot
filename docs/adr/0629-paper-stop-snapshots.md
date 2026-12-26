# 0629. Keep Windows config reads clear of paper stops

## Context

The Windows preview of #1043 returned HTTP 500 on Stop after starting
paper successfully. The log shows P&L and position-age requests close to
the command. Those routes load config on worker threads. The log has no
server traceback, so it does not establish which file operation failed.

A local reproduction made an ordinary config reader arrive at the final
replacement. Windows can deny deletion of the file while that handle is
open. Simulating that denial failed the authenticated Stop command for
each of the three read paths. A second test exposed a separate problem.
When Stop landed between the capital report's two reads, a valid arm was
counted as an unreadable record.

## Options and decision

Avoid retrying a command, repeating a write or putting read-only routes
under the cross-process writer lock. Use a Windows process-local guard
for the lifetime of a config read and for atomic publication of config.
A status reader takes no entry or save lock. The writer keeps its existing
lock order and calls the atomic writer exactly once. Keep JSON decoding,
hashing, projections and receipts outside the new guard. Use the original
loaded records and raw fields from one snapshot for capital. If a
first-arm rollback removes the file after the initial existence check,
the projection stays unreadable instead of reporting an empty account.
The report's reservation totals are still separate reads, so a Stop
between them can show a reservation mismatch until the next report.

## Consequences and reversal

Other processes still see the old or new file through atomic replacement.
A real storage denial still propagates and leaves the old file in place.
The guard covers one process only. On Windows the scheduled tick, the
MCP server, a CLI command or another program that has the file open at
the moment of the replacement can still deny it: Stop then fails and the
run stays armed. The same process can briefly wait for another config
handle, including the file flush during a save. POSIX uses the existing
atomic semantics without a mutex.

To remove the guard, first demonstrate the same cases with a Windows
reader that explicitly shares delete access. Retain the single-snapshot
records and entry count, cleanup on failure and exactly one command
receipt.
