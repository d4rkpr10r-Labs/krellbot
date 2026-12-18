# 0022 · Spot fill models

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Closing prices do not establish tradable quantity.

**Options** Infer volume from bars or declare available evidence per model.

**Decision** Registry of bar-close, next-open, depth; each run declares resolution and assumptions; bar-only shows size unknown

**Consequences** Compare results only with the resolution visible.

**Reversal** Select the legacy model without rewriting old receipts.
