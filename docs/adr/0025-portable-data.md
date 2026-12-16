# 0025 · Portable data

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Third-party datasets can have redistribution limits.

**Options** Bundle all inputs or let recipients attach matching bytes.

**Decision** Include only where redistribution is permitted; else reattach by digest

**Consequences** Missing bytes produce an unverifiable result.

**Reversal** Turn off payload transport and retain digests.
