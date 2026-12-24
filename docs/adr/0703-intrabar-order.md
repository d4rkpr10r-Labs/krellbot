# ADR 0703 · Inspect a long bracket inside a replay bar

## Context and options

One candle can span both a stop and a take-profit. Assuming a fixed path
through its high and low can reverse the exit. Use shorter candles and
preserve any remaining ambiguity.

## Decision

For a hypothetical long protected from the opening print, compare prices
against both levels in chronological order. Check the open first. If the
range touches both levels while the open is between them, report unknown.
Bind the inspection to the verified replay scenario, selected bar, levels
and SHA-256 of the submitted CSV text. Require exact reconciliation of all
five OHLCV fields and complete time coverage. The source stays unverified.

## Consequences and reversal

This read-only check can establish first touch under the supplied data.
It cannot establish execution, quantity or the strategy's actual orders.
The CSV stays in memory. Removing this control and POST route leaves
existing replay, ledger and receipt formats unchanged.
