# 1150. Isolate temporary data for each benchmark role

## Observation

A full shared-host collection stopped in the unchanged control. The
research result did not become visible within 120 seconds on pair 25.
The checkouts were on the chosen temporary volume, but the subprocess
trace showed that the browser driver wrote under the system temporary
directory instead. Only a few hundred MiB remained on that disk. The
timeout alone does not establish disk exhaustion as its cause.

## Decision

Keep the environment allowlist. Create private homes and scratch
directories alongside the disposable checkouts. Point each role's
Python and Node processes to its own scratch directory for setup and
measurement. The roles still share the same host and cache inputs.
Write an identity record when a collection subprocess exits nonzero or
cannot start, keep its original log and propagate the failure. A command
that never started has a null return code. A new invocation needs
a new evidence directory.

## Consequences

The control, application observer, sample count, serial order, timeout
and all comparison thresholds stay fixed. Preserve failed sessions.
No partial session can be spliced into a later comparison. A shared
machine remains useful for rehearsal only.

## Runtime initialization

The Windows 3.10 child failed before importing tempfile. Its error was
a failure to initialize hash randomization. A missing log then obscured
the original exit code. Preserve SYSTEMROOT when present for the Windows
runtime and Git. Do not pass caller profiles, API keys or hash seeds.
Keep the child-process check intact. A missing or unreadable log gets a
null digest on the incomplete record and the original nonzero exit still
propagates. No successful result can use this record. The designated
timing platform remains Linux.

## Temporary object store

An isolated handoff check verified both trees and all observer digests,
then failed removing the disposable repository. A background Git repack
had written into its pack directory during cleanup. Prevent the two
private fetches from starting automatic maintenance. Never change the
source repo, global settings or the timing command. Keep cleanup errors
visible and verify the restore from a fresh repository with no shared
object store.
