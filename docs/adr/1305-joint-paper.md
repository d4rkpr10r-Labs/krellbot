# ADR 1305 — One joint decision, isolated paper replay

## Context

A v2 event pack can express a prior. It cannot say which published spot
close changed it. Presenting a derived probability alone loses provenance.

## Options and decision

Choose a closed v3 envelope over a callback language or silently parsing
free-form resolution text. Bind one v2 contract and risk budget to one
explicit BTC/USD input mapping, a rules hash, cutoff, observation clock
and decision clock. The strategy ID also names the holdout key. Validate
with the same vocabulary as the standalone BTC research tool. Restrict
the model to the fixed equal-weight threshold blend. Reuse the frozen
study's later-book paper ledger and return only the joint execution.
A missing input cannot silently substitute the prior or a midpoint.

## Consequences and reversal

The operator remains responsible for matching terms to the actual rule.
An isolated replay has no account authority. A received draft or checksum
never grants execution trust. Recompute the complete receipt on local data.
Pack and recording travel separately. Removing the joint command and
disabling v3 admission leaves existing v1, v1.1 and v2 documents unchanged.
