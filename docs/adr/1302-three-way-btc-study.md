# 1302 — Frozen BTC counterfactuals

## Context

Changing a forecast and an execution assumption together confounds the interpretation of a backtest. A midpoint can be a useful probability estimate even when there is no executable later book.

## Options

Comparing only terminal cash hides skipped decisions. Comparing differently covered forecast cohorts may attribute sample selection to the spot input.

## Decision

For each predeclared prior, compare the unchanged probability, a 50/50 blend with the v1 BTC threshold probe and the pre-decision YES midpoint. Use the same next observation, deadlines, fees, size and risk caps in isolated experiment replays. Compare probability errors on common outcomes and disclose coverage across all cases. Group simultaneous BTC cutoffs together for the seeded score interval.

## Consequences

A later correction or withheld outcome cannot improve a past prediction. Missing depth blocks execution. A better Brier score may coincide with no fills or poorer cash performance. This controlled study uses one decision per contract, the first subsequent observation and a final observation when available. Its clock is the declared decision time. The native book time remains unchanged.

## Reversal

Version the study before changing weights, thresholds, probability precision, grouping or execution timing. Retain v1 inputs and hashes for reproduction.
