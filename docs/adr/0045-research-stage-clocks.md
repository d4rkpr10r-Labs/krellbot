# 0045 · Measure stage boundaries in the isolated workstation

## Context and alternatives

The NS20 Playwright timer includes command dispatch, polling and visibility
checks. It cannot distinguish an expensive simulation from result delivery.
Adding timestamps to receipts would change the public evidence. Replacing
the native browser parser with a different parser would change the workload.

## Decision

Observe the existing job manager, nominal data checkpoint and result JSON
serializer in the benchmark process. Use a monotonic clock. Keep the native
response reader and record the browser's resource end, JSON completion and
first visible total-return cell on the performance timeline. Check the
submission and result on a single-job workstation. Measure the portion of
the browser interval outside the server as dispatch and transfer. Compare
durations only across processes. Preserve the original Playwright timer.

## Consequences and reversal

Queue time includes the initial persistence and worker handoff. Compute
includes analytics and cost reruns. Storage includes sidecars. The parser
interval includes notification of the completed body to JavaScript.
The first useful summary is a mounted visible value, independent of when
Playwright next observes it. Fail on missing or conflicting boundaries.
Remove the benchmark observers to restore the old measurements. No
workstation release, API contract or receipt migration is required.
