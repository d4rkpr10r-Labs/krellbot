# 0008 · Low-latency arbitrage

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Price gaps can hide incompatible payouts.

**Options** Assume paired fills or model each leg independently.

**Decision** Build research-only paired simulation and candidate matching (Q-04, Q-07); no automated cross-venue orders

**Consequences** Report residual exposure and liquidation marks.

**Reversal** Disable pair simulation and retain the individual ledgers.
