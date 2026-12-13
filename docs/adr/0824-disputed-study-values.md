# 0824. Show the first disputed field in a frozen BTC decision

## Context

An unchanged cash balance can conceal a different intent, requested
quantity, position, price limit, observation time or reason. A selected
rerun returned both sequences, but the operator could see two apparently
identical traces beneath a mismatch warning.

## Decision

Compare the validated draft and locally reproduced fields in the same
alternative and step order used by the verifier. Show the first difference
with both values above the complete traces. Keep timestamps in integer
UTC milliseconds, quantities as exact decimal strings and hashes in full.
Reason text stays private. A reason digest can establish that the reasons
differ without disclosing their text.

Check the selected pair even when the response claims success and both
decision hashes match. Reject inconsistent or malformed evidence before
rendering either a success message or a disputed value.

## Consequences

The same evidence is available from joint and standalone BTC studies.
A successful single rerun confirms only the chosen decision. Full-study
verification still checks every decision and the aggregate result.
The transfer format, held-out data policy and private input boundaries
are unchanged.

## Reversal

An alternative view must preserve exact changed values and fail closed
when the reported agreement contradicts the displayed evidence.
