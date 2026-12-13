# 0814. Keep timed backtest equity separate from the receipt

## Status

Proposed for V-08a.

## Context

The compact research receipt contains at most 64 samples. Those samples
cannot locate a loss within a selected window of a longer simulation.
Changing the receipt would invalidate earlier hashes.

## Decision

For a nominal target backtest with analytics, capture exact ledger marks
and apply the existing buy-and-hold calculation to the same records.
An optional local sidecar uses the run ID, job ID hash and canonical
receipt hash as its path keys. The legacy run ID omits starting cash.
Flat, cost-free runs with different cash can share both a run ID and a
receipt, so the series must also name its job. The jobs service checks those keys again on read. A
SHA-256 digest detects accidental damage to the stored series. The digest
is in the same file, so it does not authenticate a local author.

Validate each mark against the corresponding trace timestamp before
returning the series. Derive UTC months and positive drawdown percentages
on demand. Leave missing evidence unavailable, including older jobs
without sidecars. See [Research visuals](../research-visuals.md).

## Consequences

The new series takes linear space and some extra simulation and write
time. Chart storage failures leave the receipt usable. No chart request
replays a strategy, reads a new market price or changes a holdout.
