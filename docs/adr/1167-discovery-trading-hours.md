# 1167 · Use only prices read while the market was open, in its own unit

## Context

Discovery checks the latest capture against the local clock and each
earlier capture against its capture time. A wallet copy checks its
capture time. Each check covers the closing time, because no read in a
capture is later than the capture. None covers the opening time for the
reads inside the capture. A market record or book read before opening
could therefore supply a midpoint, a movement, a trial or a paper fill
once the capture or the local clock passed the opening time. A copy
decided before opening could fill at the first book after it. Discovery
also never compared the settlement unit with the provider's.

## Options

Refusing every capture near the opening time would hide valid prices.
New reason codes would need new screen text for a narrow case. Checking
each read where a price is used keeps the archive and the current codes.

## Decision

A price counts only when the market record and the book were read at or
after the opening time and the payoff uses the provider's own unit. That
is USD on Kalshi and pUSD on Polymarket, from the table in
`application/exposure.py`. The closing time stays exclusive, as before.
A unit binary payoff already has a notional of 1.

In Discovery, a latest market record read before opening, or in another
unit, reads `not_open`, like an unsupported payoff. A latest book read
before opening reads `depth_unknown`. An earlier capture like either one
ends the window. No trial is offered on that evidence.

A wallet copy must also decide at or after the opening time. Otherwise,
or when the market record fails the check, it is skipped as
`market_unavailable` before the paper ledger runs. Its book must already
be later than the decision. Both timings use the same decision time.

## Consequences

A capture stays in the archive. A market can show a reason instead of
prices until the first capture taken wholly after it opens. Captures
from both adapters already name their own unit.

## Reversal

Remove the opening and unit checks to return to checking only the
capture time and the local clock. A provider that trades before its
stated opening time, or a new settlement unit, needs a versioned rule
first.
