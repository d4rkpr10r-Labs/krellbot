# 0029 · Shorts and perps

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** A short position depends on funding and liquidation rules.

**Options** Approximate inverse returns or model margin explicitly.

**Decision** Paper-only with funding, margin, liquidation where public data exists

**Consequences** Missing instrument economics block the simulation.

**Reversal** Disable new leveraged simulations and keep historical readers.
