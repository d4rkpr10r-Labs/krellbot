# 0028 · Notifications

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Operators need selective remote visibility.

**Options** Broadcast every event or require explicit channel subscriptions.

**Decision** Outbound Telegram, Discord, Slack, opt-in per event

**Consequences** Keep secrets out of events, logs and exports.

**Reversal** Disable senders while retaining local notifications.
