# 1168. Check the current trading window before reserving paper orders

## Context and options

An open contract and a fresh quote can still describe different trading
hours. A market read or quote may predate opening. A later venue update
can also move opening past a pending decision. The recording checks in
[ADR 1163](1163-replay-trading-window.md) validate individual observations,
so two valid frames can produce this last case. Rejecting every schedule
change would discard usable history. Checking just the replay input would
leave direct paper orders unprotected.

## Decision

At the paper ledger, check new orders against the latest supplied market
before reserving cash or inventory. Require USD on Kalshi and pUSD on
Polymarket. The market read, decision, post-decision book and execution
must fall within the current trading window, including opening and
excluding closing. Keep the stricter requirement for a book timestamp
after the decision. Refuse a pending decision overtaken by a revised
opening. A later decision can use fresh evidence under the updated terms.

Keep receipt lookup ahead of these checks. Preserve the existing status,
freshness and close refusals. Leave observation, cancellation, settlement
and the live gate unchanged. Keep the original USD input in the synthetic
Polymarket NO test as a rejection case. Use pUSD for its existing exact
fee, balance and native token pricing checks.

## Consequences and reversal

A refusal cannot consume depth or leave a reservation. Earlier receipts
remain readable and a changed window can still be inspected in replay.
If a venue introduces advance orders or another settlement unit, version
that paper contract with its own session and pricing rules. Historical
orders need no migration.
