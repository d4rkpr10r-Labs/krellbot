# ADR 0704 · Public spot order book observations

## Context and options

A candle cannot answer how much quantity was available at an ask. A
continuous feed needs frequent reconnects and a validated delta stream.
A public REST snapshot gives a narrower, reproducible observation.

## Decision

Request a Kraken public Depth or Coinbase Exchange level 2 book over a
fixed TLS connection on explicit selection. Reject redirects and bodies
over 4 MiB. Validate both sides, their order and the spread. Keep at most
50 levels per side. Exact decimal strings preserve reported precision.
Include the response digest and the workstation's observation time. Keep
Coinbase sequence numbers as strings. Kraken per-level timestamps cannot
stand in for an exchange sequence. Mark malformed or failed reads as gaps.

## Consequences and reversal

Each preview is independent. It can miss intermediate changes and cannot
guarantee fills or queue position. The receiver supplies no credentials,
writes nothing and never submits an order. Removing the public read path
and its disclosure leaves previous paper behavior unchanged.
