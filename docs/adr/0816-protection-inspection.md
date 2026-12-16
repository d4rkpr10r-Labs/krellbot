# 0816. Explain the entry protections that held each simulated order

## Context

A pack can hold entries after closed trades. The backtest engine records
its current protection on every stepped bar. The paper journal records
the primary reason that prevented an entry. Comparing only successful
orders can mislabel a protection as an end-of-data gap.

## Decision

Carry the backtest engine's active reason onto an otherwise actionable
entry that was never queued. A stop on this bar still has precedence.
The last dataset bar still lacks an executable next open. Record both
paper and replay blockers independently in the inspector. Distinguish
the paper same-bar hold and unavailable evidence from a minimum profit
lock, drawdown lock, cooldown and stop-loss guard.

Matching primary locks can explain identical decisions even though neither
side traded. A match does not establish identical fill prices or imply
that the two simulations will release their locks together. A missing
protection history cannot establish agreement.

## Consequences

The rule descriptions and markers derive from existing evidence. A
backtest with protections no longer says that replay has no entry gates.
Unprotected packs retain their existing gate treatment. No changes to
paper orders, lock timing, trade accounting or the journal format.
