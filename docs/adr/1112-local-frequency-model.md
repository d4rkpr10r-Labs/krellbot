# 1112 · A local model as an expiring forecast source

**Context** Forecast evaluation needs a reproducible model input before any
simulated execution. An estimate must retain its source and deadline.

**Options** Ask a hosted model, accept a free-form prediction or compute a
deterministic probability from counts available to the operator.

**Decision** Offer a versioned Beta-Bernoulli model in Forecast evaluation.
Use a uniform prior and the operator's counts of earlier resolved examples,
with no inferred labels. Review the exact provider, market, counts, time
bounds and output before recording a resolution forecast. Recompute the
review digest and expiry on registration and check the split lock in the
write transaction. Use the ordinary declaration, outcome and scoring rules.

**Consequences** No account, model download or credential is needed. The
model assumes comparable events with a common rate. It cannot verify
selection, independence or whether the counts predate the decision.
The digest checks consistency only. There is no calibration claim, automated
trade, position size or change to the holdout gate.

**Reversal** Retire the local form and endpoint while retaining ordinary
declarations. Give changed priors or input rules a new source version.
