# 1178 · Draw Research again only where its inputs change

**Context** Research redid work whose inputs had not changed. The counts
below come from this change's unit tests, run on main before it:

- Any shell render, such as navigation or a status read, rendered
  Research again (1 render; now 0).
- A selected bar worked out its decision twice, once for the rounded stop
  line and once for the exact one, and read its close three times and each
  fill's price and fee four times (now once each).
- A trace key press read the scroll offset up to four times, wrote it even
  when it would not move, and focused a row that already had focus.
- With no saved market, Research committed twice on mount. Typing in the
  setup form rendered the public candle form again. In Batch over fixed
  dates, three windows formatted their dates 22 times (now 6), and edits
  after a run read the result's metrics 18 times (now 0).
- Choosing another market there committed the new market beside the old
  venue and pair, then fixed them in a second commit. That screen is the
  one visible fault.

**Options** Leave it; add a shared cache; or keep each value where it is
made and reuse it only while its own inputs are unchanged.

**Decision** The shell keeps the Research element while the client, saved
revision, job opened from Jobs and local year stay the same. A selected
bar works out one decision; its rounded stop line and, when rounding
changed it, the exact line come from that one read, and the bar inspector
still gets the exact line. Each displayed amount is read once. A key press
reads the offset once and again only after a write, and leaves focus alone
when the target has it. An empty market list stays the same list. The
candle form renders on its own changes. Batch windows already listed, and
a loaded batch table, render again only for their own data, late member
labels or a new local year. A new market sets the batch venue and pair in
the same render. With no market the fields keep what they hold.

**Consequences** No text, layout, request or stored value changes, except
that the stale venue and pair are no longer committed. Trace rows already
render only when their pressed state changes, so they are left as they
are. These are counts, not timings: P-04's timing on named hardware is
still open.

**Reversal** Put back the inline element, the second decision call, the
repeated reads, the market effect and the inline batch rows.
