# ADR 0806 · Inspect another stop rule at one decision

## Context and alternatives

A run summary gives only the first stop. Starting an experiment at a
selected candle would lose prior positions, indicator history and queued
orders. Editing an active run would erase the evidence being examined.

## Decision

On request replay both versioned stop rules through the existing M-06
engine from the same verified starting point. A bounded optional
`selected_ms` selects an observation from the simulation. It does not
affect execution or the scenario digest. A missing timestamp returns an
unavailable result. Reject changed pack, data, time window or cost
settings before displaying a pair.

The optional fill-model declaration lives outside the paper journal line.
Hash the actual redacted record for V-03 facts, leaving M-02 responsible
for binding its own declaration to that line. An unreadable declaration
cannot erase a separately verified reference price or stop change.

## Consequences and reversal

Each click performs two isolated reads with holdout checks. The comparison
never modifies a paper run or submits an order. Removing the selector and
the two-column display restores the summary alone. The original scenario,
ordered decisions and final ledger hashes remain identical.
