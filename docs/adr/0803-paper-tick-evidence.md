# 0803 · Preserve the contemporaneous gate and order reference

**Context** A later reconciliation read cannot tell why a prior paper
entry was held. A decision's reference price can differ from its fill.

**Options** Infer the past from current state, or persist what the paper
tick observed alongside its existing decision.

**Decision** Add optional journal detail fields for paper only.
`reconcile_blocked` records the evaluated gate. `modeled_px` copies the
per-order telemetry reference for a newly sent market order in that
evaluation. Neither field drives execution. Old records remain readable.

**Consequences** A current gate cannot rewrite another bar's explanation.
Historical, duplicate or malformed observations without reliable evidence
remain unknown. Fill comparisons continue to use the original prices.

**Reversal** Stop emitting the additive fields and keep the tolerant
reader. No rewrite of the journal or wallet is required.
