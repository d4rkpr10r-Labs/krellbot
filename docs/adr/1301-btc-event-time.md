# 1301 — Bind BTC research to observed time

## Context

A venue's BTC/USD candle can close before a forecast yet reach the workstation after it. Corrections can change historical data. Contract rules can change between readings. The spot feed can also differ from the contract's settlement index.

## Options

Matching by candle start leaks a full interval. Matching only by close still leaks late publication. Recording both the bar start and the actual receipt makes these cases distinguishable.

## Decision

Bind one reviewed, strict above-or-below threshold, USD strike, named reference, UTC cutoff and spot proxy to the latest contract reading captured by the source time and strictly before the decision. Bind its market, source, event, close time and payout currency, the rule digest the capture archive stores for it and the reading's own digest. One digest covers them all.

Refuse with a named skip, never a guess: a placeholder reference, a missing or duplicated reading, Polymarket outcome tokens that disagree, a reading that shows an outcome, a market that `trading_eligibility` refuses at the decision, a market reading more than `MAX_AGE_MS` older than the decision, or missing rules.

Use only a bar that had closed and was received by the source time and strictly before the decision, at its latest revision then. Skip past the cutoff, with no such close, with two rows for one bar at one receipt time, or with a close older than one interval. Keep provider observations, proxy data and eventual settlement separate.

## Consequences

The v1 research probe assigns fixed 60%, 50% or 40% YES probabilities for the favorable side, equality or the unfavorable side. This deliberately simple, uncalibrated probe supports controlled comparisons and makes no claim about market performance. Operators must check the mapping against the contract. The probe cannot determine payouts or send orders. It is a library step: no route or page uses it yet.

## Reversal

Keep v1 reproducible and introduce another model version for a calibrated hypothesis or new timing convention. Never backdate availability to bar close.
