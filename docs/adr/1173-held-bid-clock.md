# 1173. Expire held bids at the contract cutoff

## Context

After a paper fill, a Kalshi or Polymarket listing can still report an
active market at close or after a postponed opening. The held-position
path used a recent bid to price the holding even outside those hours.
A loss policy could therefore report clear with no usable quote.

## Options

Checking the clock only when the book arrives leaves the old bid usable
until the next tick. Treating the holding as closed would invent a sale
or a payout.

## Decision

Keep the position and settlement observation separate from valuation.
Check the market observation, executable bid and valuation time against
the same opening and exclusive close. Retire the earlier price if the
holder cannot verify the market or book. Store the trading window with
an event bid. Cut off its displayed lifetime at close and check the
window on every cached read, including automatic loss checks.

## Consequences

Older cached event prices need a fresh observation. Unknown valuations
keep the configured loss policy from admitting new exposure. Status
reads stay local and read-only. Settlement, wallet balances, orders and
historical fills keep their existing semantics.

## Reversal

A later observation format can replace the window fields if it verifies
the same times on both write and read. A missing window must still
withhold current value.
