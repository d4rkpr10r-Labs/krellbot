# 1180. Derive both stop displays from one bar decision

## Context and options

The 30 warm selections on the integrated build e8dd7090 missed the 250 ms
navigation target with a p95 of 865 ms. All timestamps and closes matched.
A separate synthetic Chromium probe found that a selection still evaluated
the same decision twice. The second pass supplied only the exact stop,
repeating the position search and checks of the next bar’s fills.

Caching decisions across selections would require tracking pending fill
reads and result changes. Deriving both strings in one call avoids carrying
any decision across renders.

## Decision

Read the applicable stop once when deriving the decision. Use the entry
signal for a new position and the bar before the recorded buy for a resting
or hit stop. Never consult the current signal’s hypothetical stop for an
already open or stopped position. The final bar cannot schedule a new buy.
Preserve the full recorded digits for the title whenever rounding changes
the display. Keep missing stops unavailable and retain all fill checks.

## Evidence and reversal

Five new regressions exposed duplicate or unnecessary reads. In a private
copy of e8dd7090 with 100,000 synthetic bars and 66,666 fill rows, nine
selections after the first fill response read 438 timestamps in total,
down from 675. The separate first selection still incurs fill indexing.
These operation counts do not establish a latency change. Keep the original
benchmark, every sample and all evidence checks.

Restore the two independent decision evaluations to reverse this choice.
No trace data or execution model changes.
