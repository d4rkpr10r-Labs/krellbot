# 1204 · Dispute a recorded forecast outcome that a later reading contradicts

## Context

The registry disputed a recorded outcome only when a later final gave another result, a void included, or left the
forecast late through a moved close. Other readings that cannot stand beside a recorded outcome left it settled: the
market trading again, the market under another event, and a final dated before its own settlement, which ADR 0914
calls incoherent. The panel offered no way to read a settled contract again.

## Options

Disputing on any change of the listed close would dispute ordinary markets. Kalshi markets can close early, and a
Polymarket end date is only planned. The registry's own rule already decides when a close matters: a close at or
before the proof makes the forecast late, which is another outcome. Comparing a later settlement time with the
recorded outcome's time would need the first settlement time, which the record does not keep. Undoing a dispute on a
later agreeing reading would let the latest reading choose the result.

## Decision

A reading of the forecast's own pair (ADR 0913), stamped strictly after the recorded outcome's reading, disputes a
recorded outcome that would otherwise stand when it shows the market open, names an event other than the outcome's,
or reports a final more than five seconds before its own settlement (`settlement_evidence_error`). Only the outcome
and its target change. The declaration and the first outcome's time, close, event and proof stay. Its event joins
`events` as every reading's does. A dispute the registry already makes for another result is made as before. A
pending forecast takes no outcome from an incoherent final.

The panel offers **Recheck outcome for** a settled contract before the lock. It sends the existing outcome check.

## Consequences

A disputed forecast is purged from a new split. A sealed split and its scores keep the outcome they sealed, and the
list still withholds every record outside training. The record keeps its outcome event and gains only the events every
reading adds, so watch export, studies and event families withhold what they did before. A read at or before the
recorded outcome's time, an identical final, a missing field, a failed read or another pair adds no dispute. Paper
checks record events only, as before. A later final of a disputed record still replaces its time, close and event, as
before. An outcome an earlier build recorded from an incoherent final is disputed by a later read that is still more
than five seconds before the settlement time. After a rollback, an earlier build makes neither check and keeps the
disputes already recorded.

## Reversal

Remove `_contradicts` and the incoherent-final check from `ForecastRegistry.observe` and the recheck button from the
panel. Records already disputed stay disputed.
