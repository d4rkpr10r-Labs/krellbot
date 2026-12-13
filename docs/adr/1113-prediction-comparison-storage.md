# 1113 · Preserve paper decisions and comparison evidence across journal formats

## Context and options

The observation comparison added a member to each persisted paper decision.
Open holdings also gained a bid valuation. On the pinned rotation, a separate
book request advances the clock and can change subsequent observation times.
Replacing the historical reference would lose a correctness check. Dropping
comparison data or bypassing the valuation would hide missing evidence.

## Decision

The default `inline-v1` embeds observations in the decision. The
`sidecar-v1` storage option on PredictionRuns and ObservationScheduler
keeps the complete original decision and puts its additional observations
in a SQLite row with a monotonically increasing sequence. The decision,
attachment and current run are committed together. The attachment digest
binds its format, sequence, run, request and both exact JSON payloads.
The same reader handles retries and comparison, including mixed journals.
Legacy decisions without evidence cannot establish a match.

A provider with a combined observation may supply the holding bid through
`get_holding_book`. The market ID and timestamp must match the observed
market, and the normal freshness and bid checks still apply. This source
is recorded as `market-snapshot-v1`. Entry depth and post-intent depth
always use separate reads. Providers without this capability retain
separate holding reads.

## Consequences and reversal

The original 110-dispatch workload binds full market snapshots and the
sidecar format. A distinct 120-dispatch workload uses separate depth and
inline evidence. Both bind the complete journal, mark cache, comparison
observations and final ledger. Their timings cannot be compared directly.
No execution or fee model changed.

To reverse the storage selection, resume inline writes and keep the mixed
reader. No existing journal needs rewriting. Removing combined observations
from a provider restores separate holding reads.
