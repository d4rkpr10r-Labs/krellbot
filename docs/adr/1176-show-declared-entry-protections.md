# 1176 · Name a single-order strategy's entry protections before Start

## Context

A scheduled plan's review in **Before this paper run** already named its
cooldown, stop-loss guard, drawdown lock and low-profit lock with their
lengths in bars. A single-order strategy with the same settings showed only
the general reasons a buy can be held, although the paper tick holds its new
buys under them too ([ADR 0603](0603-closed-trade-protections.md)).

## Options

Read the account's current lock state, or word the saved settings. A lock
state describes one moment of one run and would go stale on a change of
revision. A second wording for single orders would let the two reviews drift.

## Decision

The single-order review appends the sentence the scheduled review builds,
from the same function: "Its cooldown (2 bars) and stop-loss guard (4 bars)
can hold new buys after a closed trade." Settings it cannot read give that
function's "Its protection settings could not be read: check them before
starting." A strategy without protections reads as before.

## Consequences

The review states settings, never that a lock holds now. **Spot entry
protections** in the paper risk dashboard shows the last check. The engine,
packs, digests and orders do not change.

## Reversal

Drop the call from the single-order review. Nothing saved needs a change.
