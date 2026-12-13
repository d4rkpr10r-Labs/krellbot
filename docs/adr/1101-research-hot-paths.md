# 1101 · Reuse published research results

## Context

A single visible backtest performs two cost reruns. On a 5,000-bar profile
the UI path built 15,000 explanation rows. The job endpoint deep-copied
the entire trace before encoding it, and selecting a row rebuilt the SVGs.
Changing the simulation, dropping bars or relaxing the browser deadlines
would undermine the acceptance measurements.

## Decision

Keep the same three backtests and all input, receipt, ledger and refusal
checks. Skip only explanation construction for the two private return
queries. Full cost reruns used for sweeps still build the normal output.
Serialize the published result directly to immutable response bytes. Take
a reference under the queue lock and render outside it. Never return this
reference to callers. Preserve defensive copies for mutable Python results.
Memoize the full charts by the stored receipt and trace references.

## Consequences and reversal

A completed result is immutable after publication. Any writer needing to
update a result must replace it. A new result rebuilds the charts. Row
selection and asynchronously loaded fills leave the chart inputs intact.
No migration is required. Reverting these three changes independently
restores the former allocations without changing the evidence format.
