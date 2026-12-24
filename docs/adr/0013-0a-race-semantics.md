# 0013 · 0A race semantics

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Market reads leave time for a concurrent freeze.

**Options** Check at request start or serialize final admission against a generation.

**Decision** One gate in live\_gate.py with a persisted, monotonic freeze generation; compare-and-commit at arm, resume and immediately before a buy, in the ledger transaction; uncommitted intents invalidated; actions committed first stand and are reported; survives restart

**Consequences** Record the generation on each pending decision and invalidate stale work.

**Reversal** Reject incompatible generations and drain pending decisions before rollback.
