# 0821 · Read a recurring-buy plan's own receipts, not a replay

**Context** A paper arm can run a recurring-buy plan: a spot execution
plan with a budget schedule, with or without scaled entries, profit
targets, limit buys and a holding time. The single-entry replay cannot
model its installments, so research refuses it and **Why different?**
answered *invalid strategy*, which the plan is not. Each paper tick
already journals the plan's receipt for its bar: whether a buy was due,
filled, waited or was held, and by which rule.

**Options** Replay the pack without its execution plan, which compares
a different strategy and makes up differences. Point the trader at the
Operations journal, which shows receipts one at a time and cannot find
the first block across the arm. Or answer that a replay is not
available, and list the receipts bar by bar from the same read.

**Decision** A recurring plan that passes the plan check, on any venue,
reads `scheduled_plan` (a stop or bar-timing rerun still refuses it). A
paged read adds `scheduled`: one row per bar the run evaluated since the
arm, from that tick's receipt of this arm. A row reads bought, sold,
waited, blocked or unknown, with the receipt's code and one sentence per
code: the comparison's own where it means the same, else one for the
schedule. A bar that sold, by the stop too, reads sold. A sale the
record shows was due (the strategy's exit, the plan's holding time, or a
profit target on a bar a buy was due) and not made reads the hold its
tick recorded, as the comparison reads an exit's hold. A profit sale
decided and then held on a bar no buy was due leaves no trace in the
receipt, so that bar reads waited, not due. A protection hold adds
the armed settings under ADR 0816's rule. Several ticks on one bar, no
receipt, another arm's receipt, a receipt that does not add up (its bar,
period, cap, spending against budget and allocation, or a limit's last
bar), and a reason this build does not know read unknown and are listed,
never counted as a fill or a block and never echoed. A row is unknown
exactly when its code is, so the filter's Unknown matches the count.
A test reads every
reason the engine can record from its source and fails if one has no
sentence. The answer is counts and one page filtered by `refusal_code`,
so its size does not grow with the arm; reading it is linear in the
arm's ticks, as the comparison already is.

**Consequences** Only recurring plans read differently. A non-replay
venue still reads *venue not supported* when the pack cannot be read or
is not a valid plan, and an unpaged read has no `scheduled`. A tick
that finds its bar already decided (`already_processed`) shows that an
earlier check bought or sold and its record was lost. The run journals
that fill later as reconciled, from the paper wallet's receipt. The bar
reads from that receipt, saying it was recorded late, when exactly one
of this arm checks out, and unknown otherwise; a bar with only such a
record reads from it too. Nothing is written, replayed or sent.
Receipts are simulated on this machine, never live results or market
performance.

**Reversal** Drop `scheduled` and its view. Recurring plans read as
refused again. No recorded history changes.
