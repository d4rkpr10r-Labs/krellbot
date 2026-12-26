# 1162 · Unknown paper decisions in the comparison panel

**Context** When two ticks name one bar, or a tick's quantities cannot be
read, the comparison reads the bar as unknown. Its position and action
are null, and it adds no paper marker, hold or blocked entry. The answer
still sent the first record's signal, so **Why different?** showed that
signal and called the missing fill "No recorded market order fill".

**Options** Hide the signal and fill with a rule in the browser, or have
the comparison stop sending a signal it cannot verify. It could also keep the
signal of a single tick whose quantities cannot be read, which the journal
did record. We declined that: every other part of the panel reads that bar
as unknown, and its wallet may hold a fill the tick cannot confirm.

**Decision** The comparison sends `paper.signal` as null for such a tick,
in the paged and the newest-bars view. The panel shows a null signal as
unknown. It says a tick recorded no market order fill only when its
action is known, and otherwise reads the fill as unknown.

**Consequences** Journal and Fill now agree with the markers, the
three-mode lanes, the blocked list and the attribution, which already
read that bar as unknown. The journal, classes, counts, markers, refusals
and `run_sha256` do not change. A reader that used the signal of such a
bar now gets null.

**Reversal** Send `bar.signal` again in `_paper_view`. The panel keeps
reading a null signal as unknown.
