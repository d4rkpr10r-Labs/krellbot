# 1205 · Keep historical imports in a separate sample

**Context** Historical probabilities and outcomes may have been selected with hindsight. A digest can identify an input but cannot establish when its author made a prediction.

**Options** Append historical declarations to the operator registry, create a second persistent registry, or score one document entirely in memory.

**Decision** Use the in-memory approach for version 1. Require explicit declaration, expiry, closing and observation times. Reject inconsistent contracts and duplicate horizons. Apply the same probability, horizon, age and Brier calculations. Identify the parsed document by SHA-256. Return only aggregate unverified research results.

**Consequences** This operation has no paper path and cannot change a frozen split or a declared sample. Opening two files gives two independent experiments. A missing, stale or crossed quote stays unmatched. Source strings and notes cannot appear in the aggregate.

**Reversal** A later version can save unverified result digests in a separate research namespace. It must never backdate a local declaration.
