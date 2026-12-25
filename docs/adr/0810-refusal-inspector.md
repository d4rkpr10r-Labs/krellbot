# 0810 · List blocked decisions across the whole comparison

**Context** A paged comparison shows its holds as refusal markers, one
page of bars at a time, and the strategy review counts the bars where a
gate held the signal. An operator who asks why paper traded less than
its backtest needs every held entry and exit since the arm, not one
page, with the rule each one stands for. The markers read a code by its
gate: `loss_limit_unavailable` read as the daily loss limit, and a code
the build did not know read as its gate's reasons, which is a wrong
rule.

**Options** Read the journal again for a second list with its own table
of codes, which can drift from the markers and from the codes the
engine records. Return every hold in one answer, which grows with the
run. Or list the holds the comparison already found for its markers,
across all bars, filtered and paged on the server, with one sentence
per code that the markers read too.

**Decision** A paged read adds `comparison.refusals`, built from the
per-bar holds the markers use: a paper tick's gate on the entry or exit
it was due to send and did not, the replay taking no entry on its
stop's bar, and a replay entry it could not fund. A missing fill with
no recorded gate is not a hold. Each item names its source, the signal
it held, its code, its gate, the sentence for its code, and the
absolute index, time and class of its input bar. Two holds on one bar
are two items. Counts by source, signal and code, and at most 20 items
from `refusal_start` of the list `refusal_source`, `refusal_signal` and
`refusal_code` select, keep the answer bounded. The route checks those
fields before it reads any paper evidence and answers 400
`invalid_refusal_filter` for a bad or repeated one, or one on an
unpaged read.

`CODE_TEXT` gives one sentence per code, whatever gate or direction
held it, reusing the gate's text where a gate holds one code. The
replay's two say "the replay", since on that panel "backtest" names the
linked research run. `FIELD_CODES` names the codes each journaled field
can hold, and a code reads its sentence only from a field that can
record it. A test reads those codes from the engine's source, starting
at the tick record and following the locals, dicts and functions that
feed it, the daily loss check and the protections included. It fails
when a code has no sentence or a sentence names a code nothing records,
and it edits that source in memory to show that a new code is found.
Any other code reads `unknown`, as the block's code and the marker's
action, with a sentence that says the rule is unknown. The list never
echoes it. The journal read counts the lines and files it skipped;
those in months from the arm's on are reported, since they could hold
this run's ticks.

**Consequences** A refusal marker's text is now its code's sentence on
paged reads, and so are a held bar's reason and gate text, so one bar
says one thing; unpaged reads are unchanged byte for byte. A filter or
page reads the comparison again with one bar, so the list costs one
projection per change, off the event loop. The work grows with the armed
interval and the answer does not. Recurring plan arms cannot be
compared, and forward accounts are not in the journal, so neither is
listed. A reconciliation hold is read from its tick's evidence file, so
one whose file is missing or damaged is not listed, and the journal note
does not count it. Paper evidence and the replay are simulated on this
machine, never live results or market performance.

**Reversal** Remove `comparison.refusals`, the route's filter fields and
the list. Markers and held bars read their gate's text again. Nothing is
written, so no recorded history changes.
