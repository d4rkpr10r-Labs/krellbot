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
them. A transport error must not turn into a second, unfiltered read.

## Consequences and reversal

An ambiguous tick waits for another check. No indicator sees a provisional
close from that request. Existing price selection, offline CSV semantics,
closed-only readers and live dispatch stay separate. No historical ledger
or model identifier changes. Replace the boundary check only with
equivalent confirmation and observation-time evidence from each feed.
