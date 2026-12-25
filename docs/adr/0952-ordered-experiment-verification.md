# 0952 — Reproduce the first divergent step

## Context

An unchanged final balance can hide reordered decisions or a missing stop leg. Reproducing another workstation's result must not change paper holdings, restore a run or score a local holdout.

## Options

Comparing receipts would miss the order of actions. A verifier with its own bar loop or ledger would drift from the engine it claims to reproduce. Calling the research service itself would build a float trace, a receipt and coverage for every bar, about three times the work, and it does not expose per-bar cash. Main's research loop and its leg rebuild already give every bar's legs, cash and quantity, including the entry leg of a same-candle stop.

## Decision

Spot runs call `Backtester.run` through `prepare_v1`, as a research run does, and take the legs from `record_legs`. They meet the receiving home's holdout lock through the research run's own key and check. The sender's holdout counts as declared bounds. Event runs call the exact replay, which hands a private step reader a copy of each tick's decision and account. Both run in the reader's fixed Decimal settings. The verifier checks the document, the engine and the input digest first, then the lock. Then it reruns and compares the input's identity, the costs and the starting state, then each step by group, then the final ledger. The input's count and first and last times are left to the steps, so an added, removed or retimed step is reported at its index. It bounds a spot run's work before any strategy runs.

## Consequences

A different engine build, dependency lock or input digest cannot verify. A match does not authenticate a market source. A receiving lock can refuse a run, and the refusal carries no result. A home with no lock cannot contradict the sender's holdout. The replay answers stay byte for byte the same with or without the reader. Pack lint is not bounded: it runs before the work bound and checks every variant of a declared sweep, and `record` and `verify` each lint a spot pack twice, so one near the 256 KiB limit with a 64-variant sweep can take minutes. A bound before lint would refuse packs a research run accepts.

## Reversal

Keep the v1 step shape and add a reader for future execution models. Remove the private step reader when the replay offers an equivalent read-only step stream.
