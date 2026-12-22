# 0801 · Opt-in windows for replay comparisons

**Context** ADR 0017 requires the earliest divergence over all bars. Existing
clients rely on the exact latest-bar response, including its field set.

**Options** Replace the legacy result, add a second route, or request a
window on the same session-protected route.

**Decision** Supplying `start` or `limit` opts into comparison metadata
version 1. Index the time-ordered union of paper and replay. Separate
unknowns from known differences, show each first occurrence and retain
full counts. Numeric offsets can inspect any part of the interval.

**Consequences** Both paths share replay, identity and holdout checks.
Pages are fresh reads. A new tick or an updated dataset can move the
window. Comparison metadata carries no authority to mutate state.

**Reversal** Consumers can omit the query fields. A different indexing
rule requires another version.
