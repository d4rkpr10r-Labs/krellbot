# 0019 · Recording idempotency

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Retrying a tick can duplicate a decision.

**Options** Replace existing keys or preserve them through explicit migrations.

**Decision** Keep minute keys until an explicit versioned migration

**Consequences** Recording frequency does not imply a new trading key.

**Reversal** Read old keys and refuse incompatible writes during rollback.
