# 0035 · Exit management after a paper stop

**Context** [ADR 0015](0015-stopping-with-a-position.md) requires an explicit choice. Removing the last arm also removed its venue from scheduler discovery.

**Options** Pausing an arm indefinitely leaves it resumable in the fleet. A second execution engine duplicates reconciliation. A separate exit-only record can use the existing tick.

**Decision** A paper stop transfers the record into local `paper_exits_v1` in the same atomic write that ends the arm. Pin the arm's declarative bytes by digest. For an unnumbered arm with no matching snapshot, accept only a runnable pack for the original strategy and market, or refuse detachment. On a busy tick retain the record even if a pending fill is still invisible. Select it on later ticks only while journal ownership remains positive or ambiguous. The tick still applies its existing ownership checks, with entries always suppressed.

**Consequences** A confirmed revision of the same strategy takes over. The prior record stays dormant during rearming so a failed daily limit write can roll back without losing protection. A different strategy cannot take over while the position is held. Old history alone never proves a manager exists. Protection requires fresh paper ticks. Immediate close keeps the typed pair confirmation and the existing refusal handling.

**Reversal** Refuse new stops until flat while continuing to read version 1 records until their positions settle.

**Injected paper engines** An embedded caller can supply an in-memory wallet to the low-level tick. A different instance can hold an entirely separate balance for the same pair. Bind its paused manager to the exact object by weak reference, retaining the digest-checked rules until its balance closes. The low-level disarm uses this route only for a known numbered owner with no persisted wallet. A workstation stop always transfers its durable manager. If the binding is unknown use the durable path.
