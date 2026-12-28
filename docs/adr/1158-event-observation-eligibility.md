# 1158 · Studies and forecast midpoints use the replay's opening and unit rules

## Context

ADR 1163 made the prediction replay refuse a decision or fill from a read
taken before the market's opening time, and a recording in a unit other
than its venue's. A frozen BTC study and a forecast midpoint read the same
observations without either rule. `bind` could bind a reading whose market
record or book was read before the opening. When the first reading after
the decision was that early, the replay's steps showed the refusal, but
the execution read as run, with no reason. A midpoint could come from such
a reading, or from one in another unit. A study decision with no replay to
run, for example one blocked for missing later depth, could use a reading
in another unit.

## Options

A copy of the checks in the study and the scorer could drift from the
replay's. A new reason code, or a skip for a reading in another unit,
would need a new study format and screen text, and would let a study judge
a decision the replay refuses. Dropping a forecast without a midpoint,
instead of counting it unmatched, would raise the midpoint share.

## Decision

- The rules stay beside the replay, which uses them too.
  `read_before_open(market, book)` is true when the market record or the
  book was read before the opening time. A read exactly at the opening
  counts. `own_unit(market)` is true when the payoff is in the venue's
  unit: USD on Kalshi, pUSD on Polymarket.
- `bind` skips a reading read before the opening as `before_open_time`,
  after every skip it already gives.
- The study blocks every fill as `before_open_time` when the first reading
  after the decision was read before the opening, after every block it
  already gives. That reading's book always comes after the decision, so
  only its market record can be that early.
- A decision whose bound reading is in another unit refuses the whole
  study, with the replay's message unless an earlier check refuses it.
  Only a decision that is withheld, blocked by a holdout, too late by its
  own clock or skipped by `bind` keeps its label. A decision skipped by
  `forecast`, too late only by a later reading or a late bar, or with no
  final is refused, even when nothing replays it.
- A forecast midpoint needs a reading taken at or after the opening, in
  the venue's unit. Otherwise the forecast is unmatched, as when the
  latest reading fails any other check, and an earlier reading never takes
  its place (ADR 1203).
- The close is unchanged: a decision at or after it is too late, and a
  capture at or after it gives no midpoint.

## Consequences

No new reason code or format. `before_open_time` is already a study code,
and the panels show it in their existing words.

For a decision on a read before the opening, unless it is withheld, held
out or too late by its own clock, the new skip replaces whatever main gave
it after binding: its label, its blocks and its replays. That includes a
refusal and a block on the bound reading itself. A decision whose bound reading was in another unit and
read before the opening refused the study when it replayed; it is now
skipped, so the study is accepted and scores nothing for it. A bound
reading read before the opening with no book or a stale one was judged,
with execution blocked as `missing_decision_depth` or
`stale_decision_depth`; it is now skipped.

A saved study that relied on a read before the opening now reports a
mismatch at that decision. A saved study with a decision this rule refuses
for its unit is now refused when verified or rerun, in the route's
existing words. Study files with neither verify byte for byte.

A locked forecast split keeps the midpoints it saved. The capture archive,
while it keeps a reading, can find it by its midpoint's `frame_sha256`, but
nothing rechecks a midpoint saved before this change. The historical
import (S-05) applies the same midpoint rule, so a row whose reading was
read before the opening or is in another unit is now unmatched. A withheld
midpoint lowers `paired` and the event groups with a midpoint, and leaves
`n` and the overall Brier score unchanged. The paired difference is
recomputed over the remaining pairs, as for any missing midpoint, so on a
given sample it can rise or fall. On the test fixture it rises from 0.1058
to 0.2375, and the paired-midpoint floor goes from met to one short.

## Reversal

Remove the calls outside the replay. The replay keeps its own refusals
(ADR 1163).
