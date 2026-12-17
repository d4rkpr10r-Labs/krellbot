# 0819. Distinguish reviewed forecasts and validate public outcome times

## Context

A caller can legitimately choose the local model's display name as the
source of an ordinary declaration. The name alone does not show whether
the preview and confirmation happened. A busy database can also delay
registration past expiry. A provider correction can change a contract's
event group or close without changing its binary answer.

## Decision

Only the reviewed local model path stores the server's preview digest
with its declaration. The public declaration schema rejects that field.
A matching source without the marker is explicitly unverified. This is
a local record of the confirmation path. It cannot authenticate the
operator's inputs or protect the database against local editing.

Recheck the forecast clock and expiry under the write lock before
admission. At public refresh, reject a snapshot more than 60 seconds
old. Provider observations can describe a much older settlement. Reject
finalization dated after the observation and evidence older than the
recorded outcome. A different close, event identity, result or return
to an open state after finalization marks the outcome disputed. Repeated
identical outcomes keep the first timestamp. Preserve the original
holdout and its baselines across later corrections.

## Consequences

A refused public check leaves the current record intact. Markets reloads
the registry and describes the failure. Disputes remain in the registry
and cannot supply a target to a new split. Confirmed declarations stay
eligible after expiry because expiry controls admission, not settlement.
No additional network request, schema migration or paper action is needed.

## Reversal

The optional digest may be omitted from future writes. Existing records
remain readable. Keep admission and observation times independently
checked and never recompute an existing frozen score from revised labels.
