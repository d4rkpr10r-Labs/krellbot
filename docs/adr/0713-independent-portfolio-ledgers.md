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
Each pool is one ledger: one venue, quote and timeframe, its own balance in
that quote asset, and its packs trading in declaration order as before.
Two pools on one venue, quote and timeframe are refused (`duplicate_pool`),
since one balance belongs in one pool. The window and costs are shared; a
pool takes only `packs` and `starting_capital`, and any other field is
refused before the job is saved.

Preflight every pool before scoring the first one, and name the pool in any
refusal. Keep all holdout restrictions; a portfolio never records a holdout
reveal. Use one job deadline, and check cancellation at each dataset and
before each pool's backtest.

The study hashes the ordered child inputs and the flattened pack
identities. Each ledger retains a separate run ID, complete result, audit
counts and fill-model receipt row. No combined return, net balance or
currency conversion is implied. A failed, cancelled, timed-out or
interrupted job exposes no partial results. Readers accept a pooled side-car
only whole: every pool scored, in order, under the ids its inputs give, and
matching the study's declared order. Each pool's capital, costs, window,
market, interval, pack list and result must also match its own inputs.
Anything less is unavailable, never shown as one pool.

## Consequences and reversal

The cap limits worst-case work and memory. Individual pools can have
different bar counts and observed date coverage within the requested
window. Cross-pool timing and transfer strategies require another model.
Omitting the profile restores the legacy single ledger and its eight-pack
limit. The old request checks, result format, run IDs and receipt rows are
unchanged.
