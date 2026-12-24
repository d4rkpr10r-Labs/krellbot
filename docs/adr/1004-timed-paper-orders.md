# 1004 · Closed-price limits and time exits

**Context** A 1.1 schedule can express a limit price, a deadline and a
holding time. Making every existing inspection-only plan runnable would
choose a fill assumption on the author's behalf.

**Options** Infer a fill from a low, require a depth recording, or require
the closed price and the modeled buy price to clear a declared limit at a
closed observation.

**Decision** Run limit entries in a scheduled paper plan only when the
plan names the `close_confirmed_v1` model. A due buy with an eligible entry
places one instruction at the entry's limit with the installment's quote
budget. Later due bars place no other while it waits. It fills on a closed
bar only when both that bar's close and the paper wallet's modeled buy
price after slippage and price precision are at or under the limit. A low
alone never fills it. The wallet checks its own price again before it
spends anything and refuses a price above the limit.
Units are sized at the fill from the cash available. No cash is reserved
while the instruction waits. The instruction keeps the bar that placed it,
its price and its deadline. The deadline is counted once, from that bar, in
bar time: the clock, a missed tick and a gap in the candles never move it.
The last eligible bar can fill it. A later bar expires it. Immediate-or-
cancel and fill-or-kill try only on the placing bar. Retain the freeze and
local hold generations and the plan's digest at placement. A changed or
absent generation, or a changed plan, cancels the instruction, even after
release. The outbox still checks for a racing freeze before purchase. A
pack exit, a stop fill, any hold of new buys (a pause, a freeze, a loss
limit, a protection or reconciliation hold), a refused or failed buy and a
new arm number cancel it too. Only a bar that leaves it waiting keeps it.
A flat signal does not cancel it. No missed bar is re-created.

The optional holding time starts at the bar of the first actual buy of a
position. On the first closed bar at or after that bar plus `time_exit_bars`
bars, the run sells every unit the strategy owns through its ordinary exit.
A later buy, a partial sale and a restart keep the first buy's bar. A freeze,
a pause or a loss limit never holds the sale. A bar whose exit is held,
such as while an earlier exit is unsettled, leaves it due on the next bar.
A stop or a pack exit can sell first, and nothing is sold twice.

**Consequences** Bar data has unknown executable size, so immediate-or-
cancel and fill-or-kill behave the same: all or none. The receipt records
the instruction, its state (waiting, filled, expired or cancelled), the
first buy's bar and the exit's bar. The tick record keeps the pack's own
signal, so the run screen never shows a limit buy as a buy signal or a time
exit as a sell signal. A new arm holding a position an earlier arm bought
cannot date it: it records `holding_age_unknown` and never times that
position out, while its stop and exit still sell it. Decisions use a fixed
decimal context, so the caller's context never changes them. The same
protective checks, outbox and reconciliation apply. A plan without the
model or a holding time keeps every receipt and record it had. Only paper
arms admit these plans. No live, grid or v1 backtest behavior changes.

**Reversal** Disable new arms using this optional model. Keep timed exits
and ordinary protection for outstanding positions. Retain journal receipts.
