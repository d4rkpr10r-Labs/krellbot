# 0021 · Pack evolution

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** A format extension must preserve historical identity.

**Options** Rewrite old bytes or dispatch by explicit version.

**Decision** Additive v1.1 spot, v2.x events, v3 joint; old packs keep loading and keep digests

**Consequences** Old strategy hashes remain reproducible.

**Reversal** Disable new writers while retaining compatible readers.
