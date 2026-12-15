# 1128. Show recorded paper blockers when replay data is missing

## Context

A local paper tick can contain an explicit gate while the workstation
has no dataset spanning the run. The replay then stops at the coverage
check and the operator cannot inspect the recorded blocker by rule.

## Options and decision

Fetching candles or simulating missing inputs would change the meaning
of inspection. A second endpoint would duplicate market checks and run
identity rules. Keep the windowed comparison read and return a versioned
`journal_refusals` field only for an ordinary run whose result is
`no_covering_dataset`.

Use the same eligible paper ticks and primary gate as a full comparison.
The journal records quantities, direction and the reason. Only digest-bound
evidence can add a reconciliation hold. Withhold ambiguous bars and count
them separately. Return fixed rule explanations, UTC bar stamps and
direction. The index orders paper records only. The UI offers no link
from this list into a replay bar.

## Consequences and reversal

The unavailable status remains visible. No extra market data, wallet,
holdout or replay reads are needed. Locked comparisons, scheduled
receipts and the unpaged response remain unchanged. Removing the optional
field and its renderer reverses this without rewriting recorded data.
