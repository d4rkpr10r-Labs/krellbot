# ADR 0704 · Public spot order book observations

## Context and options

A candle cannot answer how much quantity was available at an ask. A
continuous feed needs frequent reconnects and a validated delta stream.
A public REST snapshot gives a narrower, reproducible observation.

## Decision

Request a Kraken public Depth or Coinbase Exchange level 2 book on
explicit selection. Each exchange has one fixed public host. The read
uses the same keyless HTTPS opener as prediction market reads, so it
follows no redirect, waits at most 5 seconds per step, refuses bodies
over 4 MiB and honours proxy settings. Validate both sides, their order
and the spread. Keep at most 50 levels per side. Exact decimal strings
preserve reported precision. A non-finite JSON number is a gap. Include
the response digest and the workstation's observation time. Keep
Coinbase sequence numbers as strings. Kraken per-level timestamps cannot
stand in for an exchange sequence. Mark malformed or failed reads as
gaps. The route is a session-gated GET that changes no state, so a
read-only remote session may use it, like a prediction market book.

Kraken answers under its asset-pair key, which puts X or Z before older
three-letter codes, so `XBTUSD` arrives as `XXBTZUSD`. Accept only the
requested name itself or, for a six-character name, that name with X or
Z before both three-character codes. Every other key is a gap, even
Kraken's own key for the same market when only one side carries the
prefix, such as `USDTZUSD` for `USDTUSD`. Asset codes can themselves
begin or end with X or Z, so a rule that dropped one such letter could
read `AVAXUSD` as `AVAUSD`, another market. For such a pair the person
enters Kraken's own pair name, here `USDTZUSD`. Kraken reports an
unknown pair or a rate limit with HTTP 200 and a non-empty `error`
list. That is a `provider_unavailable` gap, never an `invalid_book`
one, and Kraken's text never reaches the browser. Kraken may also send
a warning beginning with `W` beside a result. Only an empty `error`
list lets a book through, so a warning is a gap too.

## Consequences and reversal

Each preview is independent. It can miss intermediate changes and cannot
guarantee fills or queue position. The receiver supplies no credentials,
writes nothing and never submits an order. Removing the public read path
and its disclosure leaves previous paper behavior unchanged.
