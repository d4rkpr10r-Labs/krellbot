# 0952 — Reproduce the first divergent step

## Context

An unchanged final balance can hide reordered decisions or a missing stop leg. Reproducing another workstation's performance must not modify paper holdings or consume a holdout.

## Options

A receipt comparison would miss action order. Reconstructing fills from displayed trades would lose entry legs on same-candle stops. Capturing the original execution loop preserves both.

## Decision

Drive the existing spot bar loop, preserving every leg. Read the spot home only for its holdout policy. Observe each tick of isolated event replay through a Python-only callback. Validate input, model and initial state, then compare decisions, fills, cumulative fees, settlement, quantity and cash in order before the final ledger. Report the first differing projection.

## Consequences

A different engine build, dependency lock or input digest cannot verify. A matching experiment does not authenticate a market source. A receiving holdout can block a run. The sender's holdout remains evidence and grants no local permissions.

## Reversal

Retain the v1 projection and add a reader for future execution models. Remove the private callback when an equivalent read-only step stream is available.
