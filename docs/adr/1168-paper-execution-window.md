# 1168 · Buy in a paper run only from reads taken after opening, in the venue's unit

## Context

A paper run checks the market's status and trading hours against the
local clock. A market record or book read just before opening could
therefore still decide and fill a buy once the clock passed the opening
time. A contract recorded in another unit could be bought. A later
record can also move the opening past the reads behind a decision that
is waiting for newer depth.

## Options

The paper ledger cannot judge the last case. It sees one market record
and the book that fills, not the reads the decision rested on. Its own
tests also price data in any unit. Every paper run, scheduled check and
replay reaches the ledger through the run's tick, and wallet copies
already check their reads (ADR 1167).

## Decision

Check in the run's tick, before any decision and after every refusal
that came first. The latest market record must settle in its venue's
unit from `execution/family_risk.py`: USD on Kalshi, pUSD on Polymarket.
Otherwise the check refuses with `settlement_unit_mismatch`. That
record, the book the check reads, and the market record and book behind
a waiting decision must be read at or after the record's opening time.
Otherwise the check refuses with `before_open_time`. A read exactly at
opening counts, as in ADR 1164 and ADR 1167. A waiting decision whose
saved read times are missing or malformed is refused with
`invalid_observation_time`. One saved without a readable choice is
refused with `invalid_market_data`, as Polymarket runs already were. On
Kalshi that check used to raise and stop the scheduled pass.

A waiting decision that fails on its own reads, its saved data or the
unit is dropped at once, so it never fills. The check gives that reason,
or the reason of an earlier refusal when one applies, and the next check
decides again. A decision that has lapsed anyway, after 60 seconds or a
new fee schedule or fee model, is dropped without a refusal, as before,
and the same check decides again. When only the check's own record or
book was read too early, it buys nothing and the decision keeps waiting,
as a replay's pending decision does (ADR 1163). A run that holds a
position still observes it. The ledger, recovery and wallet copies are
unchanged.

## Consequences

These refusals reserve no cash and use no depth. Runs, receipts and
replay digests where nothing is refused stay the same. A market record
without a readable opening time still fails when it is read.

Replays run the same tick. A recording that decided or filled from a
pre-opening read, or in another unit, now replays differently: a saved
experiment or study reports a mismatch at that step, and its saved
replay evidence no longer reproduces.

Polymarket's book time is the one the venue sends. Kalshi's is the time
of the read. A book older than 60 seconds was already refused as stale,
so a quiet Polymarket book whose time is from before the opening is
refused here only in the first minute after it.

## Reversal

Remove these checks from the run's tick. No stored data changes.
