# 0027 · TradingView inbound

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Alerts can influence simulated exposure.

**Options** Accept public callbacks or authenticate opt-in loopback deliveries.

**Decision** Loopback, HMAC-signed, opt-in, rate-limited, journaled, paper only

**Consequences** Reject unsigned, repeated or stale requests before paper execution.

**Reversal** Disable the endpoint without losing receipts.
