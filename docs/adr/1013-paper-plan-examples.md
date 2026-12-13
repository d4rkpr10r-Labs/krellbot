# 1013. Make paper plans discoverable in Strategies

## Context

A v1 example can teach a one-position rule, but a label cannot turn it into a
recurring buy or a ladder. A first-time operator should be able to run the second
buy without constructing an execution object from a schema.

## Options

Changing the original catalogue would alter existing examples. Generating plans
only when the user clicks Start would hide the instructions they are reviewing.

## Decision

Offer separate, complete v1.1 example documents directly in Strategies. Show the
selected market, assumptions, size limits, stop and scheduling model before the
operator chooses it. Require explicit confirmation to replace editor contents.
Cancel that confirmation after another edit or selection. Use the same local draft,
validation, Run and forward account paths as for a hand-authored document.
Choosing a plan never saves, validates, arms, submits data or grants evidence.

## Consequences

The examples are editable text with illustrative prices and parameters. The
scheduled examples need eligible closed bars. The other examples require a
recording or continued manual observations. Offline tests exercise the same
documents the browser offers. The v1 catalogue and its hashes stay unchanged.

## Reversal

Remove the chooser and example documents. Existing owned drafts retain their
bytes, identities and normal paper controls.
