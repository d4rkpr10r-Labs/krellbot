# 0020 · Streaming

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Providers differ in capacity and reconnect behavior.

**Options** Force streams or measure against bounded REST polling.

**Decision** Build behind a flag with REST fallback; default to whichever measures better

**Consequences** Report gaps under either transport.

**Reversal** Switch the flag to REST while retaining sequence metadata.
