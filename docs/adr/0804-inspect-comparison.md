# 0804 · Inspect one bar in the active paper comparison

**Context** The first disagreement may be far from the most recent
tick. A detached chart can refer to another pack or time window.

**Options** Send the user to generic history, or expose a bounded
evidence view inside the current run.

**Decision** Read a window of 25 bars on demand. Present a projection
of the exact verified rule, input candle, tick and fills under separate
anchors. Include the bar timestamp, index and pack and dataset hashes
in the local fragment. Do not send raw journal records.

**Consequences** A user can reload the evidence on the same active
market. The UI refuses a changed bar identity or a changed window
between pages. Some historical fills and prices can remain unknown.
An unknown bar, or a due bar neither side has, before the first
difference is named, so the first observed difference is never read as
the first one. The newest-1,000 response keeps its shape; only paged
reads add fields.

**Reversal** Remove the on-demand panel and its additive projection.
No recorded evidence or state transition depends on this UI.
