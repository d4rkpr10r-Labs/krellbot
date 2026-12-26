# 1105 · Separate prediction execution time from observation age

## Context and options

Live public requests vary in size, availability and rate limits. A replay
alone misses the rotating paper checks. A capture-only loop misses fills.

## Decision

Pin one synthetic 100-frame replay per provider and one 90-pass loop over
ten watched and armed Kalshi markets. The packaged fixtures come from the
repository’s synthetic venue fakes. Use the real replay, isolated order
ledgers, scheduler, request window, age calculation and archive. Replace
the feed and the capture reader with in-memory adapters. Each logical
read reserves one request window slot. The fixture's capture reads
once. The real capture makes several reads. Advance the mock clock by
one millisecond per dispatch. A wait raises instead of sleeping.

Report CPU-host elapsed time separately from ages on the mock timeline.
Include every complete snapshot after the initial sweep. Refuse missing
coverage, changed hashes, missing elapsed time or inconsistent machine data.
Refuse a capture 30 seconds old or more after the initial sweep. Refuse
a run without exactly one filled decision. Refuse a pass that names a
failed run, a paused provider or a failed capture, even when the run
recovers later. Digest only the fields the claims rest on, so a field
added elsewhere changes no hash. Name the row and key of a changed fact.

The scheduler's pace decides the counts (ADR 0404). Each run buys at its
first check. A held position is next checked after 240 seconds, outside
the 90 passes. So the loop has one check per run, 10 in all.

## Consequences and reversal

These observations characterize workstation processing. They do not
measure production freshness, network costs or rate limits. No release
behavior changes. A different tape, clock or execution model needs a
new workload ID and independent reference. To reverse, retain the input
and checked evidence and remove the offline command.
