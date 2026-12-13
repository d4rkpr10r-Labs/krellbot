# 1001 · Recurring paper orders

**Context** A v1 signal can stay true for many bars. Its next buy previously required a flat wallet. A scheduled plan needs a durable budget across ticks and restarts.

**Options** Buy a percentage of cash on every positive signal, reconstruct spending from the last journal row, or commit a fixed installment together with the wallet mutation.

**Decision** For a validated 1.1 market schedule, the first observed closed bar anchors the cadence for that arm. Allocate at most the lesser of the plan cap and initial paper balance times the risk cap. Allocate the full scheduled budget on a fill, clip the last installment, and record the exact debit including fee. Rounding dust stays in cash. Skips consume no budget. Never catch up missed buys. Record skipped slots as a count on the next observation, with anchor, interval and timestamp. A single stop covers the entire strategy-owned quantity and cannot move down on an additional buy.

**Consequences** The paper wallet commits its latest fill receipt in the placement transaction. The snapshot supplies committed spending. The journal records skipped slots and supplies their cadence without modifying the wallet. Scheduled context is handed to a placement only inside the outbox send callback, per ADR 0001. A new arm starts a new budget. An unchanged v1 rule still needs a flat position. Unsupported order combinations remain inspectable. No live authority or historical replay engine is changed.

**Reversal** Disable 1.1 recurring admission for new arms. Continue managing already open paper exits. Retain existing wallet receipts.
