# 0955 — Separate future reads from indicator sensitivity

## Context

Recursive indicators can move when history is shortened. Data corrections legitimately change the decision at the corrected timestamp or later. Neither observation alone demonstrates lookahead.

## Options

A P&L-only comparison conflates these effects. Comparing only decisions misses future-dependent indicators that stay on the same side of a threshold.

## Decision

Verify the original spot result and receiving-home holdout before diagnostics. Mutate and separately remove the suffix after a selected boundary. Correct a single bar without changing its timestamp. Count exact changes to indicators, implicit ATR stops and per-bar targets on the identical historical prefix. Report post-correction effects separately. Remove warm-up history and compare only common timestamps where both sides are ready.

## Consequences

A changed earlier value is evidence of a causal violation. Warm-up sensitivity and corrected-history effects remain visible separately. An empty shared ready window has unknown sensitivity. Passing these perturbations cannot prove causality everywhere. There are no new executions on the paper ledger.

## Reversal

Keep the original input digest and report the chosen perturbations if an additional diagnostic is adopted. Never classify changes at or after a corrected timestamp as earlier leaks.
