# 1175 · Separate a scheduled backtest order from its execution

**Context** An entry while flat can schedule a buy for the next open even
when the available cash buys less than the smallest lot. The simulator
then reports a missed entry and the fill file contains no leg. A resting
stop can also sell before a scheduled exit executes.

**Options** Infer a fill from the signal, require a completed round trip,
or check the run's recorded legs on the next bar. The first choice can
invent a trade. The second hides entries that remain open.

**Decision** Keep the close decision and planned timing visible. Show the
execution outcome separately using the existing fill read. Require a
positive quantity on the correct side at the next trace timestamp. A
protective stop sale cannot confirm a scheduled signal sale. Report no
matching fill when the record is available and contains none. Show
unknown for missing or ambiguous evidence and indicate a pending read.

**Consequences** The first entry decision remains available from the
trace while its execution is checked. Current-bar fills stay on their
own bar. No added requests, simulated orders or receipt changes.

**Reversal** If the engine adds a versioned link from an order to its
execution, read that evidence directly. Keep the timestamp checks for
older results.
