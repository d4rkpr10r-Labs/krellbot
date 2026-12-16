# 1177. Isolate spot depth and queue arithmetic

## Context

M-03 and M-07 use 72 digits for spot book fills and FIFO totals, but copy
rounding, exponent limits and traps from the caller. With floor rounding,
subtracting a fully filled quantity leaves negative zero. The resulting
receipt can differ for the same recorded book and order.

## Options

Normalizing serialized zeros addresses one symptom. A caller with a narrow
exponent range can still fail a valid fill. Changing the process defaults
would also affect unrelated calculations.

## Decision

Run the existing arithmetic in private copies of an explicit decimal context
matching the current 72-digit calculation under normal Python defaults. Use
the same context for each fill and for FIFO totals. Pin default receipt
hashes and exercise the same orders with different caller contexts.

## Consequences

Existing default results, model identifiers, fee math and liquidity rules
stay unchanged. A custom caller context can no longer change these results.
Previously stored receipts remain intact.

## Reversal

Revert the isolated contexts if equivalent isolation moves to a shared
arithmetic layer. Any intentional change to default results requires a
versioned model and a separate decision.
