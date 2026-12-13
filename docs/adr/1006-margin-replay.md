# 1006 · Isolated paper margin

**Context** [ADR 0029](0029-shorts-and-perps.md) requires explicit funding,
margin and liquidation. Available spot candles do not establish those terms.

**Options** Reuse spot holdings, use a separate simulation with supplied
public economics, or couple to a derivative account.

**Decision** Replay one linear position with isolated quote collateral.
Bind the underlying to the registry and require the operator's recorded
contract terms, marks and complete rate calendar. A funding event changes
collateral before testing maintenance. Keep short proceeds locked. Charge
transaction costs on each execution and an additional liquidation fee on
forced closure. Resolve ambiguous stop and liquidation touches against the
position. A liquidation ends trading in that replay.

**Consequences** Pinned experiments explain sign, costs and cash flows.
Mark extremes can overstate losses, especially across gaps. This model
cannot infer exchange solvency, verify a recording's origin, model queue
position or access a real margin account. No wallet or deployment state
changes. New exposure is blocked on recorded freeze bars.

**Reversal** Disable new margin runs at the command boundary while
retaining plan validation, prior receipts and the deployment refusal.
