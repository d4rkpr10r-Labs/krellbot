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
Write an identity record when a collection subprocess exits nonzero,
keep its original log and propagate the failure. A new invocation needs
a new evidence directory.

## Consequences

The control, application observer, sample count, serial order, timeout
and all comparison thresholds stay fixed. Preserve failed sessions.
No partial session can be spliced into a later comparison. A shared
machine remains useful for rehearsal only.
