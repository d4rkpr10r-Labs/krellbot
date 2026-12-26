# 1161 · Age discovery trials by the limit and times the feed states

## Context

The trial route refuses evidence once the latest capture, its market record
or its book is over 60 seconds old, or once the contract closes. The page
aged only the book, against a 60-second constant of its own. A fresh book
with an older market record kept **Try on paper** on after the server
would refuse it. Rows with a match but no book never aged. The page's timer
started after the first paint and read only the wall clock: a slow answer
or a late effect left an expired trial on, a clock set back turned one on
again, and a click between ticks could send it.

## Options

Asking the server about each row adds requests for an answer the feed
already holds. A single expiry time per row hides which read aged, so the
page could not say why. Sending each market record's time and the limit
lets the page age rows the way the server does and name the cause.

## Decision

Feed and scan answers add `max_age_ms`, the engine's `MAX_AGE_MS`, and each
row's `market_observed_ms`. The page turns a row off once its older read is
over that limit, or at the close, and says which. It counts from when the
read was sent, as the larger of wall and steady time, never decreasing. It
reads that clock on every render, ticks from a layout effect, and checks
again on a click and when a hidden tab is shown. A running trial keeps
its button until the server answers, and its row shows the expiry after
that. An answer without `max_age_ms`, from an older engine, uses 60
seconds counted from when it is shown, as before. The trial route is
unchanged and still decides.

## Consequences

A slow scan, sleep or a clock set forward can turn a trial off early.
Reading again offers one on fresh evidence; nothing else turns it back
on. No recording, digest, trial rule or provider request changes.

## Reversal

Remove the two fields and the page's use of them. The trial route needs no
change either way.
