# 1207. Keep uploaded historical scores separate in Markets

## Context

An operator may have an existing sample with known outcomes. The file
can contain hindsight, repeated horizons or incorrect family boundaries.
Reusing the local evaluation workflow could let an unverified sample
appear to qualify for held-out assessment.

## Decision

Give historical research its own file selector and explicit scoring
action. Send only the selected file to the workstation's authenticated
history endpoint with a CSRF token. Pass the original bytes so the API
can reject repeated JSON properties. Keep the 2 MiB and 2,000 row limits.
Identify the parsed document with the server digest.

The existing history endpoint remains available for arithmetic checks.
The workstation projects a sample below any ADR 1206 floor to counts
before storing a result in UI state. Compare integer counts before
rounding. Require the unverified origin, valid digest, bounded counts
and consistent scores. Reject a response claiming any held-out finding.
Above the floors the shared tables describe only the submitted sample.

## Consequences

A new file clears the old report. Errors expose no submitted content.
Neither a local declaration nor a frozen sample can change. No historical
file can be promoted, admitted to a holdout or used as a paper instruction.

## Reversal

Removing this panel leaves the independent historical API and local
forecast evaluation intact. A later reporting policy must update both
the assessment projection and historical display tests together.
