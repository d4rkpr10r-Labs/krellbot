# 1301 — Bind BTC research to observed time

## Context

A venue's BTC/USD candle can close before a forecast yet reach the workstation after it. Corrections can change historical data. The example spot feed can also differ from the contract's settlement index.

## Options

Matching by candle start leaks a full interval. Matching only by close still leaks late publication. Recording both the nominal close and actual receipt makes these cases distinguishable.

## Decision

Bind one reviewed, strict above-or-below threshold, USD strike, named reference, UTC cutoff and spot proxy to the latest pre-decision venue rules and identifiers. Use only a completed bar received by the as-of boundary and strictly before decision. Prefer the most recent revision known then. Skip closed contracts, missed cutoffs, missing observations and closes older than one interval. Keep provider observations, proxy data and eventual settlement separate.

## Consequences

The v1 research probe assigns fixed 60%, 50% or 40% YES probabilities for the favorable side, equality or the unfavorable side. This deliberately simple uncalibrated hypothesis supports controlled comparisons. Operators must check the mapping against the contract. The probe cannot determine payouts or send orders.

## Reversal

Keep v1 reproducible and introduce another model version for a calibrated hypothesis or new timing convention. Never backdate availability to bar close.
