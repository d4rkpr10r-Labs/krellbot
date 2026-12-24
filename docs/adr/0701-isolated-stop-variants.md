# ADR 0701 · Isolated stop variants

## Context and options

The ETH fixture exits one bar earlier in paper because the stop rose during
the rally. Making all historical backtests ratchet would change old results.
Changing a running paper stop would also change the evidence under review.

## Decision

Follow [ADR 0023](0023-stop-semantics.md). Keep the default backtester on
`static_v1`. An explicit replay can instead select `ratcheted_v1`. Both
models run the same strategy targets on a fresh Decimal ledger with next-open
signal fills. The raised stop takes effect on the next bar. Paper price-step
rounding and forming-bar pricing remain distinct.

The variant runs only after the original comparison's pack, covering data
and holdout checks pass. The scenario hash covers the model, pack and dataset
digests, engine version, market, window, history, cash and costs. A separate
ordered digest covers each bar's time, signal, stop state, fill legs and
position. The ledger hash covers final cash, quantity and marked equity.

## Consequences and reversal

Each request is read-only and reruns the current verified window. A changed
window gets a different scenario digest. Disable the variant API and control
to revert, leaving historical results and paper management unchanged.
