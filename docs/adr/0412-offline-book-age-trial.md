# 0412 · Replay local observation ages without affecting transport selection

## Context

The workstation can collect a comparison even if an exchange refuses both
requests. D-10 needs a repeatable way to inspect those gaps and exercise
stream selection when a machine has no network permission.

## Options

Using an operator's active worker folder would risk changing its transport
choice. Reimplementing the selector in a benchmark could diverge from the
workstation. Reading the same bytes in an isolated fixture home exercises
the worker's own checks without promoting the evidence.

## Decision

The `book-age-trial/v1` verifier replays the captured bytes in temporary
fixture storage. It requires an explicit evaluation time and labels supplied
recordings unverified. It exposes groups by ordinal, without market names,
native identifiers, book content, paths or notes. The synthetic rehearsal
uses four hand-built feeds, then disconnects them. Both paths retain
[the worker's existing rules](0410-local-observation-age.md).

## Consequences

A digest identifies the input bytes but cannot authenticate the source.
Missing transport ages stay unknown. An offline result never sets a real
worker preference or qualifies a provider. Keep the report local pending
permission for redistribution.

## Reversal

Remove the trial module and its runbook. No production file, preference,
ledger, release policy or recording format requires migration.
