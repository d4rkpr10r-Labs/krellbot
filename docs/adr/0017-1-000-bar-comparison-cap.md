# 0017 · 1,000-bar comparison cap

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** A recent slice can omit the causal bar.

**Options** Search displayed rows or scan all evidence before paging.

**Decision** Find the earliest divergence over the full interval before truncation; page around it

**Consequences** The first index is stable across page sizes.

**Reversal** Use a full scan if an acceleration index becomes invalid.
