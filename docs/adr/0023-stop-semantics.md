# 0023 · Stop semantics

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** A raised paper stop can diverge from a static backtest.

**Options** Silently normalize past runs or label distinct variants.

**Decision** Ratcheted and static as selectable versioned models; history never silently changed

**Consequences** The ETH example must reproduce both paths.

**Reversal** Disable new variants and keep version-aware replay.
