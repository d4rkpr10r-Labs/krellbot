# 0906 · Opt-in queue and latency sensitivity for event replay

## Context and options

Recorded public depth omits competition between observations. Estimating
priority from timestamps alone invents a queue. Instead, let an operator
declare how much native depth competitors take before this order arrives.

## Decision

The optional `prediction-paper-queue-v1` scenario waits for a strictly
post-intent book at or after the chosen delay, then removes a fixed quantity
from the best eligible side in price order. For Kalshi NO, use YES bids.
Polymarket uses the selected native asks. Crossed books remain invalid.
Only the replay subclass adjusts execution depth. Signal formation,
standard paper orders, venue fees and safety checks keep their existing
rules. Scenario evidence and single-decision reruns bind both assumptions.

## Consequences and reversal

A delayed order can wait, expire, miss entirely or fill less. This does
not infer actual trader priority, cancellations or queue movement. Omitting
the option restores the original execution model and hash domains.
Retain the pinned model name and reader when revising the assumptions.
