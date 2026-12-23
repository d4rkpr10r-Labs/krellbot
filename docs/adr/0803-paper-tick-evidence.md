# 0803 · Preserve the contemporaneous gate and order reference

**Context** A later reconciliation read cannot tell why a prior paper
entry was held. A decision's reference price can differ from its fill.

**Options** Infer the past from current state, or persist what the paper
tick observed alongside its existing decision.

**Decision** Keep every journal byte unchanged. After a successful paper
journal append, write a separate record under `evidence/paper-ticks-v1/`
keyed by the digest of the redacted JSON object with sorted keys, leaving out `detail.fill_model`, which the journal stores in its own verified sidecar and the reader re-adds last. A file that is not a regular file of at most 4 KiB reads as unknown. Verify the body digest,
tick digest and armed pack hash on read. `reconcile_blocked` records the evaluated gate. `modeled_px` copies the
per-order telemetry reference for a newly sent market order in that
evaluation. Neither field drives execution. Old records remain readable.

**Consequences** A current gate cannot rewrite another bar's explanation.
Historical, duplicate or malformed observations without reliable evidence
remain unknown. A failed auxiliary write cannot block an order. These
hashes detect mismatches, not deliberate forgery. This evidence stays local.
Fill comparisons continue to use the original prices.

**Reversal** Stop writing auxiliary records and keep the tolerant
reader. No rewrite of the journal or wallet is required.
