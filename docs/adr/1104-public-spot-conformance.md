# 1104 · Independently interpret the public spot tape

## Context and options

Two command surfaces can call the same simulator. Agreement then misses
a shared simulation bug. A hosted benchmark also adds network variability
and may require accounts or data rights.

## Decision

Ship a second implementation using only Python’s standard library. It
accepts exactly the published spot-v1 strategy, CSV and scenario digest.
Read CSV, compute crosses, execute legs and record each bar without
importing the production engine, indicator library, receipt builder or
accounting helpers. Verify the production receipt against the original
fixture separately. Compare hashes before considering speed, and publish
the complete comparable set from both implementations.

## Consequences and reversal

This establishes parity on the fixed workload only. It establishes no
performance ranking and says nothing about a different strategy, engine or
exchange. The tape leaves some stated rules untested. `bench/README.md`
lists them. A new spec requires a different workload ID and reference. If
the engine's model changes on purpose for this workload, update the
independent interpreter, `reference.json` and the README rules together,
then write the output of `python -m bench.conformance` to
`conformance.json`. To
revert, remove the comparison, retain the inputs and withdraw any claim
that depended on this report.
