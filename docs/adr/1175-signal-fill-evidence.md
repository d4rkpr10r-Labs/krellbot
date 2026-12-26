# 1175 · Separate a scheduled backtest order from what the run recorded

**Context** Research's selected bar said "The buy fills at the next bar's
open." after an entry, and "The sell fills at the next bar's open." after
an exit. The engine does not always do that. From 0.0000001 starting cash
every buy rounds to a zero quantity, so the run records no fill at all. A
resting stop whose low is reached on the next bar sells first, at the
stop less slippage, and the scheduled sale never happens. Without the
run's fills, the first entry still claimed its buy.

**Options** Keep inferring the fill from the signal, which can invent a
trade. Match the next bar's legs to the scheduled order by side and
quantity and print "confirmed" or "unknown"; the record does not link a
fill to a rule, so that is still inference, and it needs its own checks.
Or say what was scheduled, then list what the record holds on the next
bar.

**Decision** The decision note says the order is scheduled for the next
bar's open. A separate line lists every leg the run recorded on the next
bar, in order, as the bar's fill list words it, or says no fill is
recorded there. It says when the fills are still being read or are
unavailable, and when the next row has no time or another row has the
same time, as the bar inspector ([ADR 1129](1129-inspect-spot-bars.md))
does. It never reports no fill from a record it could not read. Only an
entry or exit with a later bar gets the line.

**Consequences** No new request, route or engine change: the line reads
the fills the selected bar already reads for that load and job. The
decision itself, the stop line, the fill list, the inspector and the chart
are unchanged.

**Reversal** Restore the two notes and remove the line. If the engine
ever records which order a fill came from, in a versioned field, read
that instead.
