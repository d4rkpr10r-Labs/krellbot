# 0012 · 0A freeze scope

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Spot and binary entries share one operator control.

**Options** Freeze individual screens or enforce the policy in application services.

**Decision** Blocks arm, resume, every new buy (spot, Kalshi, Polymarket), retained signals, scheduled entries, MCP and Krell tool paths. Continues settlement, reconciliation, protective exits, manual close, recording, isolated analysis

**Consequences** Every entry path must check the same state while exits continue.

**Reversal** Revert clients only with a fail-closed gate in place.
