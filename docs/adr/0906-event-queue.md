# 0906 · Opt-in queue and latency sensitivity for event replay

## Context and options

Recorded public depth omits competition between observations. Estimating
priority from timestamps alone invents a queue. Instead, let an operator
declare how much native depth competitors take before this order arrives.

## Decision

The optional `prediction-paper-queue-v1` scenario waits for a strictly
post-intent book at or after the chosen delay. The default replay matches
a decision against its first post-intent book. With the scenario, the
ledger still checks that first book, with its market, time, fees and price
grid. The assumptions only remove depth from it. Depth that the arrival
book no longer shows at the same price is removed. Then competitors take a
fixed quantity from the best prices. For Kalshi NO, use YES bids.
Polymarket uses the selected native asks. A crossed first book or arrival
book stays invalid. An off-grid level that the default match could reach
keeps all its depth, so the ledger refuses the order there whenever the
default match would. When the default match's cash reserve is not
available, the ledger checks the first book unchanged. The ledger's own
checks of that book therefore come first. When the order arrives, the
market must still be open, the forecast current and the arrival book
fresh. Only the replay subclass adjusts execution. Signal formation,
standard paper orders, venue fees and safety checks keep their existing
rules. Scenario evidence and single-decision reruns bind both assumptions.

## Consequences and reversal

The assumptions only remove depth. A decision never meets more contracts
or better prices than in the default replay, and it never passes a check
that the default match fails. Without a delay, a decision that the default
match refuses is refused for the same reason. With a delay, a later book
can refuse it first for another reason, for example after a pause or when
the forecast expires, or a new decision can replace it. Its receipt
records the first later book's times. A delayed order can wait, expire,
miss entirely or fill less. A missed entry can still lead to a later
decision that does better. This does not infer actual trader priority,
cancellations or queue movement. Omitting the option restores the original
execution model and hash domains. Retain the pinned model name and reader
when revising the assumptions.
