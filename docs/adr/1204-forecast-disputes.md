# 1204 · Dispute a settled forecast outcome that a later reading contradicts

## Context

The registry disputed a recorded outcome only when a later final gave another result, a void included, or left the
forecast late through a close or settlement time at or before its proof. Two later readings that a settled result
cannot stand beside left it settled and scored: the market trading again, and the market under another event. The
panel offers an outcome check only for a contract with a pending forecast.

## Options

Disputing on any change of the listed close would dispute ordinary markets. Kalshi markets can close early, and a
Polymarket end date is only planned. The registry's own rule already decides when a close matters: one at or before
the proof makes the forecast late, which is another outcome.

A final dated before its own settlement could dispute a result, or settle nothing. ADR 0914 reads it as the clocks
disagreeing. Ignoring it would let a corrected later result score where the registry disputes it, and disputing on it
would let a lagging clock dispute a good forecast for good.

Late, void and unresolved outcomes have no target, every split purges them, and only the list shows them. A dispute
would replace the reason they carry with a vaguer one and change no score.

A Polymarket outcome recorded before pairs were kept (ADR 0913) has no pair, so a reading may be of another listing.

A control to recheck settled contracts was tried and taken out. A person could recheck only the forecasts they got
wrong, which can remove only losing forecasts from the scores.

Undoing a dispute on a later agreeing reading would let the latest reading choose the result.

## Decision

A reading of a settled forecast's own listing, stamped strictly after the outcome's reading, disputes it when it
shows the market open or names an event other than the outcome's. Its own listing means any Kalshi reading, or a
reading of the pair a Polymarket forecast keeps. Only the outcome and its target change. The declaration and the
first outcome's time, close, event and proof stay. Its event joins `events` as every reading's does. Disputes the
registry already made, and finals dated before their own settlement, are read as before.

No control is added. A contradiction is found when a reading happens anyway: an outcome check of a contract with a
pending horizon, which reads every horizon, or a direct call of the outcome-check route.

## Consequences

A disputed forecast is never scored and a new split purges it. A sealed split and its scores keep the outcome they
sealed, and the list still withholds every record outside training. The record keeps its outcome event and gains only
the events every reading adds, so watch export, studies and event families withhold what they did before. A read at
or before the outcome's time, an identical final, a missing field, a failed read, another pair or a paper check adds
no dispute.

The panel does not read a contract again once none of its forecasts is pending, so a later contradiction of it goes
unseen unless the route reads it. The route checks any declared contract. Checking only the contracts you got wrong
can remove only losing forecasts, so those scores are not an honest sample.

A later final of a disputed record still replaces its time, close and event, as before. After a rollback, an earlier
build makes no such check and keeps the disputes already recorded.

## Reversal

Remove `_contradicts` and its use from `ForecastRegistry.observe`, and the two sentences about it from the panel's
step 2. Records already disputed stay disputed.
