# 1174. Require the venue unit on final paper results

## Context and options

A Kalshi YES position of 1.75 contracts received a paper payout of
1.75 USD from a final result labeled pUSD. The reverse mismatch is
possible on Polymarket. Checking the recording and the entry leaves
the final public read unchecked. Simply ignoring the result would hide
the contradiction from the operator.

## Decision

Before a final result can pay or correct a paper position, check the
settlement unit used for new orders in [ADR 1168](1168-paper-execution-window.md).
Kalshi requires USD and Polymarket requires pUSD. Keep the shared
status and timestamp checks first. Preliminary observations keep their
existing meaning. The paper ledger records a unit mismatch as unresolved
without copying an untrusted label into the receipt.

Use the existing evidence comparison for retries and same-time
contradictions. Preserve prior cash, payout and position accounting.
Only a newer valid final can settle or change the payout. Record just
the difference from any prior payment.

## Consequences and reversal

The operator can see an unresolved position and the strategy keeps its
existing restriction on new exposure. Valid settlement receipts, import
checks and prior ledger entries stay unchanged. A new venue settlement
unit would need a versioned unit rule for both entry and payout. No
currency conversion or account migration is implied.
