# 0626 · Reuse verified facts about an open scheduled position

## Context

[ADR 0035](0035-managed-paper-exits.md) lets a confirmed revision take over
a held paper position. A new arm number previously lost its time exit and
profit basis. A fresh recurring budget could also double the allocation.

## Options and decision

Blocking rearm would remove an existing recovery path. Copying the prior
receipt wholesale would revive old instructions. Instead, at a tick with
positive ownership and no current wallet receipt, match the latest change
in quantity for this paper venue, strategy and pair. Require a prior numbered
arm, the same quantity still held and agreement between its wallet receipt
and the journal including JSON value types. Never search past a disputed
trade, stop or flat balance. An empty feed heartbeat with no position or
trade fields supplies no new evidence and leaves this check intact.

Use the original anchor, allocated amount and lower of the recorded and
current caps. A fresh arm starting flat still gets its own budget under
[ADR 1001](1001-recurring-paper-orders.md). Preserve the first fill time,
weighted basis and completed target count where recorded. The new revision
supplies the interval and holding duration. An entry level outside a shorter
ladder starts at its first level. Once a partial sale has executed, the
remaining position cannot grow even if the revised target list is shorter
or removed. Revalidate the resting stop independently. No waiting bid transfers.

## Consequences and reversal

Missing evidence holds additions and any derived exit that lacks its basis
or clock. Keep the normal stop, signal and explicit close paths. This uses
an extra local journal scan until the new arm commits a wallet receipt.
Historical receipts and replay behavior remain unchanged. To reverse,
require affected positions to close before enabling fresh schedule budgets.
