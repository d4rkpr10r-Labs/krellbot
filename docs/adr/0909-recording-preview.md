# 0909 · Keep recording previews bound to replay input

## Context

The history window panel expects a string for its immediate summary.
Large recordings stay as browser files. Loading them as strings would
undo the bounded import in ADR 0907. Normalizing JSON in the browser
would also hide repeated fields from the server.

## Decision

Retain the provisional small-file summary and direct replay. Add an
explicit local check for both sizes that consumes the recording alone
through the existing bounded reader. Reuse replay validation with a
one-frame minimum for inspection. Return a fixed set of coverage fields
and the canonical digest. After inspection require that digest on replay
and refuse conflicting operator evidence. Execution still needs two frames.

## Consequences and reversal

A check followed by replay reads the recording twice. The request owns
all temporary data. No upload handle, account, external request or new
persistent format is needed. The digest identifies content and cannot
establish origin. Removing the preview button and endpoint leaves direct
replay and the earlier optional expected-digest check available.
