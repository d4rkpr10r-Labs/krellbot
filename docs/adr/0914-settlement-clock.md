# 0914. Verify public settlement evidence before paying a paper position

Accepted for E-03b.

## Context

A final response can identify a winner and also report a settlement time in the future. The public read and the later recording capture have distinct clocks. An open response can also include a result, a settlement value of zero or a settlement timestamp. Those fields contradict an open book. A preliminary result during a dispute can legitimately remain pending.

## Decision

Validate every recorded frame against the contract's observation clock in the shared preview and replay path. Preserve the raw provider fields for inspection. A contradictory frame prevents replay before any strategy step.

For an observed paper position, keep the contradictory report as unresolved evidence, including its clock conflict. Preserve inventory, cost basis and any previous payout. The same contradiction cannot pay or reverse cash on retry or after restart. A different report at the same observation time remains disputed. A later valid final can reconcile the position once, including a correction to an earlier payout.

An open report with settlement fields also blocks exposure, supersedes older reservations for that market and discards a waiting signal. A later clean read requires a new decision. Genuine closed, determined, disputed and amended reports retain the existing pending behavior. A timestamp is optional where the provider does not supply one.

## Consequences

A previously accepted contradictory recording now fails preview. Keep the original for diagnosis and use a fresh capture with consistent observations. Neither the ledger format nor the cash calculation changes for coherent evidence. There is no automatic correction to an existing home without a further public check.
