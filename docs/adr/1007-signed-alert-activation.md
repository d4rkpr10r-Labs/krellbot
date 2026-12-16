# 1007 · Signed local alert activation

**Context** The existing alert preview leaves accounts untouched. A hosted
TradingView webhook cannot reach the workstation directly. [ADR 0027](0027-tradingview-inbound.md)
requires authenticated, opt-in, journaled, rate-limited loopback intake.

**Options** Expose a callback, treat an alert as an order, or let a trusted
local sender activate one selected paper revision.

**Decision** Restrict acceptance to a loopback peer using the existing
session, Origin and CSRF gates. Require a distinct HMAC over the raw alert,
revision, starting cash and current freeze generation. Match an operator-selected
rule and one exact ticker. Check freshness and serialize a durable per-rule
cursor before calling the normal paper service with the pinned bytes and
initial generation. Journal the outcome without credentials.

**Consequences** Entry alerts can arm a strategy. They cannot supply
orders, skip the tick or control live funds. A refusal consumes that trigger.
After a crash operators reconcile pending outcomes instead of retrying
blindly. A local shared secret authenticates the sender only. Its owner
must authenticate upstream messages.

**Reversal** Remove the startup mapping and restart. This preserves journal
history and leaves current paper runs under normal supervision.
