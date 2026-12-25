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
its entry, which the static stop model keeps. The paper search ends at a
tick that decided to exit, sold or not, since the paper exit cancels the
stop before it sends and the journal does not say whether that cancel
ran. It also ends at a tick that journaled its stop missing
(`no_double_order` for a stop it put back, `ensure_stop_failed` for one
it could not confirm), since the journal records that order but never
its level.

When a paper tick raises its resting stop, it reads the first resting
stop back by client order id, with `order_by_coid`, a read ADR 0001
allows outside `_dispatch_place`. Only when the wallet's stop rose does
it add `{"from", "to"}` as an optional `stop_change` to the version 1
supplement of ADR 0803. Both levels must fit in 14 integer digits and 18
places, the bounds the expanded-spot rules accept for a market number,
checked before any digit is written. Every price a venue rule's price
step gives fits. A damaged wallet level, such as `1E-999999999999999999`
or thousands of digits, records nothing: written out, it would exhaust
memory or push the record past the 4 KiB cap and cost its other fields.
The writer keeps only what the reader accepts. A failed read records
nothing, and nothing the read-back raises reaches the tick. The journal,
wallet, ledger and orders are unchanged.

**Consequences** Ticks written before this change, and any missing or
malformed record, show no raise, so their stop fills name no setter. So
does a stop that fired after an exit decision or a put-back stop, unless
a raise recorded since left exactly its trigger. A stop placed without
the venue's rules (the metadata fallback) can carry more places than the
bound, and a raise from it is not kept. A reader without this change, as
after a rollback, still verifies the record and ignores the extra key. A
bar with no marker recorded no event, which does not prove nothing could
have happened. The raise is local evidence. Its hashes detect
mismatches, not forgery.

**Reversal** Stop writing `stop_change` and remove the markers. Readers
tolerate both, and no recorded history is rewritten.
