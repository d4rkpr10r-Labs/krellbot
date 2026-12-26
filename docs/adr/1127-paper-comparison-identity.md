# 1127. Keep comparison evidence with its paper run

## Context

A paper strategy can stop and start again in one second, and journal
ticks carry whole seconds. The comparison chose a run's ticks by market,
pack ID and time, so an earlier run's decision or refusal in that second
appeared on the new run. A page, block list or link also survived the
restart when both runs used the same pack, data and bars.

## Options and decision

Changing journal records would alter recorded evidence, and pack bytes
alone cannot tell two starts of one revision apart. A version 2 in the
existing supplement file ([ADR 0803](0803-paper-tick-evidence.md)) would
change the version 1 record a rolled-back build reads. So after the
version 1 record, a paper tick writes a separate version 2 record under
`evidence/paper-ticks-v2/`. It holds the tick key, the pack digest and the
run's number from `last-arm-id`, under its own body digest. The version 1
record stays byte for byte as before. An unnumbered run writes no
version 2. A record that is not whole, or holds no valid number, proves
nothing.

Before the interval is calculated, a tick whose evidence names another
run or another pack is left out. A tick that no evidence ties to this run
stays, but its bar reads unknown (`run_identity_unknown`), without the
paper decision, when another run may have journaled it. That covers the
run's start second when its number is above 1 or the journal holds an
earlier tick of this pack on this market. It also covers every second up
to the latest tick that evidence ties to another run, as after a clock
set back. Identical ticks from two runs share one key, and so one record
naming the last writer. None of them is left out on its word.
Typed refusals and scheduled plans are unchanged. A scheduled buy checks
its own run number in its receipt.

A paged answer adds `comparison.run_sha256`, a hash of the market, pack
digest, start second and number. Later pages, block lists and **Journal**,
**Rule**, **Trigger** and **Fill** links check it. The unpaged shape is
unchanged.

## Consequences and reversal

Journal records, orders and receipts are unchanged. A failed write leaves
the tick as it was. A build that reads only version 1 reads the same
fields. The released beta reads no supplement. A link saved before this
change, or for another run, reads as changed. A comparison reads up to
two more small files per tick. A read between a tick and its record can
show that bar unknown until the record is written. A digest shows that a
record is whole, not who wrote it.

Without evidence the runs cannot be told apart. This applies to an
earlier run whose records are missing with the clock set back, or whose
only ticks share the start second of an unnumbered or first numbered run.
It also applies to a number given again after `last-arm-id` is lost
([PARKING](../milestones/PARKING.md)) in the earlier run's second, or
with the clock set back to it.

To reverse, stop writing version 2 and the run hash. Version 1 and every
earlier answer still read.
