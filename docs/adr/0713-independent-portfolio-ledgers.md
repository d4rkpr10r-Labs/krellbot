# 0713. Independently funded portfolio pools

## Context

A researcher can run eight saved revisions sharing cash, clock, venue and
quote. A single shared balance across venues implies immediate settlement.
A combined return across quotes requires a conversion series and valuation
policy that are absent from these local inputs.

## Options and decision

A single converted ledger adds assumptions. Separate jobs obscure which
groups belonged to one study and how they were ordered. Add an opt-in
`pools_v1` profile to `research.portfolio` with at most 16 revisions total.
Each venue, quote and timeframe combination has its own balance in the
quote asset. Packs on that ledger trade in declaration order as before.
Preflight every group before scoring the first one. Keep all holdout
restrictions. Use one job deadline and check cancellation at each dataset
and pool boundary.

The study hashes ordered child inputs and flattened pack identities. Each
ledger retains a separate run ID, complete result and audit counts. The
fill-model declaration binds to that ledger ID and interval. The study
can contain several intervals, so a shared declaration is ambiguous. No
combined return, net balance or currency conversion is implied. A failed
or cancelled job exposes no partial results.

## Consequences and reversal

The cap limits worst-case work and memory. Individual pools can have
different bar counts and observed date coverage within the requested
window. Cross-pool timing and transfer strategies require another model.
Omitting the profile restores the legacy single ledger and its eight-pack
limit. The old result format and receipt hashes are unchanged.
