# 0721 • Paper observations across a candle boundary

## Context

A public read can start before a candle closes and finish afterward.
OKX can explicitly report that a row is still forming. Its price remains
useful for paper pricing, but the scheduler must not infer a confirmed
close from elapsed time.

## Options

Using only the completion time can promote an unconfirmed price. Using
only the request time can accept a stale signal. Automatically fetching
again would hide an uncertain read and consume another request.

## Decision

Bracket the public price read, including response consumption and pack
interval lookup. Refuse a signal if the interval cannot be established,
the clock went backward, or the observation crossed a UTC interval, an
actual candle close or the expiry of a recent closed candle. Record a
pair-specific fetch failure through the existing journal path. A fresh
read begun exactly at close can qualify if the provider checks pass.
Identify four-argument closed-only readers by signature before calling
them. When the scheduler substitutes a public transport, inspect the
reader behind that wrapper. Keep the public transport for both kinds of
reader. A transport error must not turn into a second, unfiltered read.

For protective stops, dropping the entire observation could hide a low
that already touched a stop. Recheck the resting stop after processing
closed bars, even if those are the only bars returned. If it remains
active, check provisional lows in chronological order, excluding bars
that have not yet opened. Advance each pair's persisted stop cursor
only through bars closed at both ends of the read,
and cap the initial cursor by the stop activation time for both entries
and repairs. A later observation can still supply a lower final low.

## Consequences and reversal

An ambiguous tick waits for another check. No indicator sees a provisional
close from that request. Existing price selection, offline CSV semantics,
closed-only readers and live dispatch stay separate. No historical ledger
or model identifier changes. Replace the boundary check only with
equivalent confirmation and observation-time evidence from each feed.
