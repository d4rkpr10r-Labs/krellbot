# 1158. Check trading hours and settlement units before scoring

## Context

A recording can say an event is open while its opening time is still
ahead. A file can also assign a Kalshi contract the Polymarket settlement
unit, or the reverse. Checking only that all frames agree would accept
the same mistake repeated across the entire recording. A missing later
book prevents a fill but still allows a forecast comparison.

## Decision

Check the event, book when present, and capture against the recorded
trading window. Use the provider's settlement unit, USD for Kalshi and
pUSD for Polymarket. Refuse to bind a BTC study to an ineligible
observation. Preserve the explicit late decision when a valid earlier
observation precedes the cutoff.

Apply the same trading window check to the first later open observation
before handing its depth to the replay engine. The market update and
quote can each predate opening even when the replay clock is later.
Keep the existing missing-depth and deadline skips. A terminal result
can still settle the contract after trading closes.

For forecast evaluation, keep the declaration and withhold the midpoint
if these checks fail or the contract has closed by declaration time.
Using a previous quote would conceal the problem in the latest one.

## Consequences and reversal

The checks apply before a joint replay or a study export can use the
observation. A valid study with missing depth can still report a skip.
Existing frozen samples and valid receipt bytes stay unchanged.
If a venue introduces a different settlement unit or pre-open trading
session, version the provider rules and retain this interpretation for
earlier recordings.
