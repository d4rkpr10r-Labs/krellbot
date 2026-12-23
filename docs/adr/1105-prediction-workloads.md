# 1105 · Separate prediction execution time from observation age

## Context and options

Live public requests vary in size, availability and rate limits. A replay
alone misses the rotating paper checks. A capture-only loop misses fills.

## Decision

Pin one synthetic 100-frame replay per provider and one 90-pass loop over
ten watched and armed Kalshi markets. The packaged fixtures come from the
repository’s synthetic venue fakes. Use the real replay, isolated order
ledgers, scheduler, request window, age calculation and archive. Replace
the feed with an in-memory adapter that consumes a budget slot per
logical read. Advance the mock clock by one millisecond per dispatch.

Report CPU-host elapsed time separately from ages on the mock timeline.
Include every complete snapshot after the initial sweep. Refuse missing
coverage, changed hashes, missing elapsed time or inconsistent machine data.
Refuse a pass that names a failed run, a paused provider or a failed
capture, even when the run recovers later.

The scheduler's pace decides the counts (ADR 0404). Each run buys at its
first check. A held position is next checked after 240 seconds, outside
the 90 passes. So the loop has one check per run, 10 in all.

## Consequences and reversal

These observations characterize workstation processing. They do not
measure production freshness, network costs or rate limits. No release
behavior changes. A different tape, clock or execution model needs a
new workload ID and independent reference. To reverse, retain the input
and checked evidence and remove the offline command.
