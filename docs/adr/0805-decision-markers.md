# 0805 · Place each decision marker on the bar its evidence names

**Context** A signal, the order it sends and its fill can land on
different bars. A stop fill sits on the tick that accounted it, after
the candle that crossed it, at a trigger an earlier tick set. The paper
tick's own stop raise left no record: the journal holds no stop price
and the wallet keeps only the current level.

**Options** Infer markers and raises from candles and the current
wallet, or read markers from recorded evidence and record the one
missing fact, the raise.

**Decision** Derive markers on read from what a paged comparison has
already verified: the paper tick and its supplement, the wallet's fills
and the replay. Each marker names its source, kind, action, rule and the
absolute index of the decision it answers. Paper fills sit on the
accounting tick and replay fills on their execution bar, linked back
across pages. A paper intent needs `modeled_px`, the reference of an
order actually sent. A refusal reads each side's own record, so it stays
visible where the positions already differ. A stop fill links to the bar
that crossed it and to what set its trigger: for paper, the latest
recorded raise, only if it left exactly that trigger; for the replay,
its entry, which the static stop model keeps.

When a paper tick raises its resting stop, it reads the first resting
stop back by client order id, with `order_by_coid`, a read ADR 0001
allows outside `_dispatch_place`. Only when the wallet's stop rose does
it add `{"from", "to"}` as an optional `stop_change` to the version 1
supplement of ADR 0803. A failed read records nothing and never reaches
the tick. The journal, wallet, ledger and orders are unchanged.

**Consequences** Ticks written before this change, and any missing or
malformed record, show no raise, so their stop fills name no setter. A
reader without this change, as after a rollback, still verifies the
record and ignores the extra key. A bar with no marker recorded no
event, which does not prove nothing could have happened. The raise is
local evidence. Its hashes detect mismatches, not forgery.

**Reversal** Stop writing `stop_change` and remove the markers. Readers
tolerate both, and no recorded history is rewritten.
