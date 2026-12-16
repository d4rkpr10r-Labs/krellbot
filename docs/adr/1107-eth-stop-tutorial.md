# 1107 · Ship reproducible offline stop examples

## Context

A new user has no paper history. The existing comparison inspects an
active run. A tutorial should work before the session connects, including
when a different market is already running.

## Decision

Use the 24 synthetic J10 Coinbase ETH-USD bars and breakout pack already
covered by V-06. Reproduce the versioned stop comparisons at four explicit
ATR distances using the M-06 engine. Store the resulting evidence with
the frontend. Permit changes to the distance and show the corresponding
precomputed pair. Keep the open state and chosen distance in component
memory. The example has no trading or storage client.

## Consequences

Inspection needs no credentials, data, network or mutable paper account.
The selector is limited to the published alternatives. The default pair
retains the original divergence. A wider distance can make both rules
exit on the same subsequent bar. Any engine update that changes these
receipts requires a reviewed regeneration. Reverting the Workspace link,
component and static inputs removes this feature with no migration.
