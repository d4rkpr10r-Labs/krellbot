# 0015 · Stopping with a position

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Removing an arm can strand a position.

**Options** Detach immediately or retain an exit-only manager.

**Decision** Never orphan; default keeps protective exits managed, user may close now

**Consequences** The operator can see who still protects each position.

**Reversal** Block detachment until flat if managed exits are unavailable.
