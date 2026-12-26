# 1102 · Publish deterministic engine inputs and expected evidence

## Context

Browser latency includes launch, polling and rendering. A second engine
needs a readable simulation contract and observable events before any
comparison can be meaningful. A market download varies over time and may
require redistribution rights. A terminal equity check misses reordered
decisions and offsetting fee errors.

## Decision

Publish an original 24-hour synthetic tape, bounded v1 pack, explicit
terms and versioned evidence. The tape includes a next-open entry,
a same-bar stop, a gap and a normal exit. Profile only the production
engine loop on each fresh engine. Reconstruct the complete ordered fill
legs afterward. Keep exact ledger values and event hashes attached to
each duration. Reject drift from the reference even when all repetitions
agree with one another. Derive the reference on the same simulation
version and cross-check it against the workstation research service.

## Consequences and reversal

The short engine timings and 100k browser timings are separate workloads.
Neither proves cross-engine equivalence. The pinned reference changes
only with an explicit workload or model revision. Keep earlier tapes
available when introducing a new one. Removing this command leaves all
workstation receipts and simulation rules unchanged.
